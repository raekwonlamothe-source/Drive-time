# Save this code as app.py

# modules

import streamlit as st
import pandas as pd
import seaborn as sns
import matplotlib.pyplot as plt
from google.cloud import bigquery
import warnings


# config

sns.set_theme()
sns.set_style("whitegrid")
sns.set_style("whitegrid")

BUCKET = 'new_fenrir_configs_js'
bucket_name = 'gs://new_fenrir_configs_js/route_accuracy/odin_paths'
client = bigquery.Client(project = 'dev-ops-ocn-planning-analytics')

plot_defaults = {"linewidth": 5, "capstyle": "round", "figsize": (9, 3), "legend": True}
warnings.filterwarnings("ignore")
# --- 1. Setup and Query ---
# This assumes you have already initialized the BigQuery client
# client = bigquery.Client(project='your-project-id')



# --- 3. Function to Get Filter Options ---
@st.cache_data
def get_filter_options():
    """Queries BigQuery to get unique sites, retailers, and shifts."""
    
    # This query now filters for numbers 1 and 2, not strings '1' and '2'
    options_query = """
    SELECT DISTINCT
        start_site_name,
        retailer,
        delivery_shift
    FROM
        `prd-mf-ocn-mart.Distribution_Derived_Restricted.p_routing_planned_facts`
    WHERE
        start_site_name IS NOT NULL
        AND retailer IS NOT NULL
        AND delivery_shift IN (1, 2) -- <-- Quotes removed here
    ORDER BY
        start_site_name;
    """
    df_options = client.query(options_query).to_dataframe()
    
    sites = ['All'] + sorted(df_options['start_site_name'].unique().tolist())
    retailers = ['All'] + sorted(df_options['retailer'].unique().tolist())
    shifts = ['All', 'AM', 'PM']
    
    return sites, retailers, shifts

# --- 4. Main Data Loading Function ---
@st.cache_data
def get_data(site_filter, retailer_filter, shift_filter):
    """Fetches data from BigQuery based on filters and returns a DataFrame."""
    
    where_clauses = []
    if site_filter != 'All':
        where_clauses.append(f"rpf.start_site_name = '{site_filter}'")
    if retailer_filter != 'All':
        where_clauses.append(f"rpf.retailer = '{retailer_filter}'")
    if shift_filter != 'All':
        # --- THIS LINE IS CORRECTED ---
        # The quotes around {shift_filter} are removed
        where_clauses.append(f"rpf.delivery_shift = {shift_filter}")

    filter_string = " AND ".join(where_clauses)
    if filter_string:
        filter_string = "AND " + filter_string

    # The rest of the function (the big SQL query) stays the same
    # ...

    sql_query_drive_time = f"""
    WITH params AS (
      SELECT
        DATE_TRUNC(CURRENT_DATE('Europe/London'), WEEK(MONDAY)) - INTERVAL '7' DAY AS start_date,
        CURRENT_DATE('Europe/London') AS end_date
    ),
    drop_level_details AS (
      SELECT
        rpf.route_name, rpf.delivery_date_key, rpf.start_site_name, rpf.retailer, rpf.delivery_shift,
        dpf.planned_drop_seq_number, rpf.planned_start, raf.site_depart_time,
        dpf.planned_arrival_time,
        TIMESTAMP_SUB(TIMESTAMP(daf.actual_scan_first_tote), INTERVAL '50' SECOND) AS actual_arrival_time,
        dpf.planned_ending_time,
        daf.actual_end AS actual_ending_time,
        daf.order_number,
        IF(TIMESTAMP_SUB(TIMESTAMP(daf.actual_scan_first_tote), INTERVAL '50' SECOND) > daf.delivery_window_end, 1, 0) AS is_late,
        daf.delivery_window_end
      FROM
        `prd-mf-ocn-mart.Distribution_Derived_Restricted.p_routing_planned_facts` AS rpf, params
      LEFT JOIN `prd-mf-ocn-mart.Distribution_Derived_Restricted.p_routing_actual_facts` AS raf
        ON raf.route_name = rpf.route_name AND raf.delivery_date_key = rpf.delivery_date_key AND DATE(raf._PARTITIONTIME) BETWEEN params.start_date AND params.end_date
      LEFT JOIN `prd-mf-ocn-mart.Distribution_Derived_Restricted.p_drop_planned_facts` AS dpf
        ON rpf.route_name = dpf.route_name AND dpf.delivery_date_key = rpf.delivery_date_key AND DATE(dpf._PARTITIONTIME) BETWEEN params.start_date AND params.end_date
      LEFT JOIN `prd-mf-ocn-mart.Distribution_Derived_Restricted.p_drop_actual_facts` AS daf
        ON dpf.order_number = daf.order_number AND dpf.delivery_date_key = daf.delivery_date_key AND DATE(daf._PARTITIONTIME) BETWEEN params.start_date AND params.end_date
      WHERE
        DATE(rpf._PARTITIONTIME) BETWEEN params.start_date AND params.end_date
        AND rpf.platform_source = 'OSP'
        AND dpf.cfc_downloaded_flag = 'Y'
        {filter_string}
    ),
    drive_time_legs AS (
      SELECT *,
        COALESCE(LAG(planned_ending_time, 1) OVER (PARTITION BY route_name, delivery_date_key ORDER BY planned_drop_seq_number), planned_start) AS planned_drive_start_time,
        COALESCE(LAG(actual_ending_time, 1) OVER (PARTITION BY route_name, delivery_date_key ORDER BY planned_drop_seq_number), site_depart_time) AS actual_drive_start_time
      FROM drop_level_details
    ),
    route_level_summary AS (
      SELECT
        route_name, delivery_date_key,
        COUNT(order_number) AS total_drops,
        SUM(is_late) AS late_drops,
        SUM(TIMESTAMP_DIFF(planned_arrival_time, planned_drive_start_time, MINUTE)) AS planned_drive_minutes,
        SUM(TIMESTAMP_DIFF(actual_arrival_time, actual_drive_start_time, MINUTE)) AS actual_drive_minutes
      FROM drive_time_legs
      GROUP BY 1, 2
    )
    SELECT
      (actual_drive_minutes - planned_drive_minutes) AS drive_time_difference,
      total_drops,
      CASE
        WHEN total_drops BETWEEN 1 AND 10 THEN '01-10 drops'
        WHEN total_drops BETWEEN 11 AND 20 THEN '11-20 drops'
        WHEN total_drops BETWEEN 21 AND 30 THEN '21-30 drops'
        WHEN total_drops > 30 THEN '31+ drops'
        ELSE '0 drops'
      END AS order_bin
    FROM route_level_summary
    WHERE total_drops > 0
      AND (late_drops / total_drops) >= 0.25
    """

    print(f"Running query for site: {site_filter}, retailer: {retailer_filter}, shift: {shift_filter}")
    df = client.query(sql_query_drive_time).to_dataframe()
    return df

# --- 5. Sidebar with DYNAMIC Filters ---
st.sidebar.title('Route Performance Filters')

try:
    # The 'try' block now just gets the options and creates the dropdowns
    site_list, retailer_list, shift_list_display = get_filter_options()
    
    site_selection = st.sidebar.selectbox('Select a Site:', site_list)
    retailer_selection = st.sidebar.selectbox('Select a Retailer:', retailer_list)
    shift_selection_display = st.sidebar.selectbox('Select a Shift:', shift_list_display)

except Exception as e:
    # The 'except' block provides fallback dropdowns if the query fails
    st.sidebar.error("Could not load filter options. Using default values.")
    st.sidebar.error(e)
    site_selection = st.sidebar.selectbox('Select a Site:', ['All', 'Spoke Park Royal'])
    retailer_selection = st.sidebar.selectbox('Select a Retailer:', ['All', 'Ocado', 'Morrisons'])
    shift_selection_display = st.sidebar.selectbox('Select a Shift:', ['All', 'AM', 'PM'])

# --- This conversion now happens OUTSIDE and AFTER the try/except block ---
# This guarantees the 'shift_selection_for_query' variable is always created.
if shift_selection_display == 'AM':
    shift_selection_for_query = '1'
elif shift_selection_display == 'PM':
    shift_selection_for_query = '2'
else: # This covers the 'All' case
    shift_selection_for_query = 'All'


# --- 6. Main Page ---
st.title('Drive Time Performance Report')

# Now, this line will always work because shift_selection_for_query is guaranteed to exist.
df_drive_time = get_data(site_selection, retailer_selection, shift_selection_for_query)

if df_drive_time.empty:
    st.warning("No data found for the selected filters.")
else:
    # Filter out outliers
    df_filtered = df_drive_time[
        (df_drive_time['drive_time_difference'] < 200) &
        (df_drive_time['drive_time_difference'] > -100)
    ]
    
    st.subheader(f"Analysis for {len(df_filtered)} Routes")
    
    # Create the plot
    fig, ax = plt.subplots(figsize=(12, 7))
    sns.histplot(
        data=df_filtered,
        x='drive_time_difference',
        bins=40,
        kde=True,
        stat='percent',
        ax=ax
    )
    ax.set_title('Distribution of Drive Time Difference (Outliers Removed)', fontsize=16, fontweight='bold')
    ax.set_xlabel('Difference in Drive Time (Minutes)', fontsize=12)
    ax.set_ylabel('Percentage of Total Routes (%)', fontsize=12)
    ax.axvline(0, color='red', linestyle='--')

    st.pyplot(fig)
    st.write("Data Sample:", df_filtered.head())