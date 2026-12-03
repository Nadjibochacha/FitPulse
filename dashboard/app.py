import json
import sys
import threading
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from database import get_db
from data_generator.stream_simulator import (
    get_stream_status,
    run_wearable_stream,
    stop_wearable_stream,
)
from queries.analytics_queries import (
    find_nearby_workouts,
    get_daily_calorie_rollup_q5,
    get_recent_activities_q2,
    profile_collection_schema,
)
from queries.queries import get_streak_leaderboard_q6, ingest_activity_q1

CITY_PRESETS: dict[str, tuple[float, float]] = {
    "Constantine": (6.6147, 36.3650),
    "Algiers": (3.0588, 36.7538),
    "Oran": (-0.6331, 35.6971),
    "Annaba": (7.7667, 36.9000),
    "Setif": (5.4137, 36.1898),
    "Batna": (6.1741, 35.5559),
    "Touggourt": (6.0580, 33.1053),
    "Ouargla": (5.3250, 31.9493),
    "Bejaia": (5.0843, 36.7559),
    "Tlemcen": (-1.3167, 34.8828),
    "Ghardaia": (3.6785, 32.4891),
    "Biskra": (5.7281, 34.8504),
}


@st.cache_resource
def get_dashboard_db():
    return get_db()


def render_stream_sidebar() -> None:
    """Sidebar controls for Feature 3: Live Wearable Stream Simulator."""
    st.sidebar.divider()
    st.sidebar.subheader("Live Wearable Stream")

    status = get_stream_status()
    is_running = status.get("is_running", False)

    duration_sec = st.sidebar.slider("Duration (seconds)", min_value=5, max_value=120, value=20, step=5)
    interval_sec = st.sidebar.select_slider(
        "Event interval (seconds)",
        options=[0.2, 0.5, 1.0, 2.0],
        value=0.5,
    )

    col_start, col_stop = st.sidebar.columns(2)
    with col_start:
        if st.button("Start stream", disabled=is_running, width="stretch"):
            worker = threading.Thread(
                target=run_wearable_stream,
                kwargs={
                    "duration_seconds": duration_sec,
                    "interval_seconds": interval_sec,
                    "include_multicity_anomaly": True,
                },
                daemon=True,
            )
            worker.start()
            st.rerun()

    with col_stop:
        if st.button("Stop stream", disabled=not is_running, width="stretch"):
            stop_wearable_stream()
            st.rerun()

    if is_running:
        st.sidebar.info(
            f"Streaming active: {status['events_ingested']} / {status['target_events']} events "
            f"(avg {status['avg_latency_ms']:.2f} ms)"
        )
    elif status.get("events_ingested", 0) > 0:
        st.sidebar.success(
            f"Last run: {status['events_ingested']} events ingested "
            f"(avg {status['avg_latency_ms']:.2f} ms)"
        )

    if status.get("last_event"):
        last = status["last_event"]
        st.sidebar.caption(
            f"Latest: `{last.get('device_type')}` by `{last.get('user_id')}` "
            f"in {last.get('city')} ({last.get('latency_ms')} ms)"
        )


def main() -> None:
    st.set_page_config(
        page_title="FitPulse Dashboard",
        page_icon="💓",
        layout="wide",
    )

    db = get_dashboard_db()
    users = list(
        db["users"]
        .find({}, {"_id": 0, "user_id": 1, "name": 1})
        .sort("user_id", 1)
    )

    st.title("FitPulse")
    st.caption("Live fitness activity and analytics")

    if st.sidebar.button("Refresh dashboard", width="stretch"):
        st.rerun()

    if not users:
        st.warning("No users found. Seed the FitPulse database before using the dashboard.")
        return

    user_by_id = {user["user_id"]: user for user in users}
    selected_user_id = st.sidebar.selectbox(
        "Select user",
        options=list(user_by_id),
        format_func=lambda user_id: (
            f"{user_by_id[user_id].get('name', user_id)} ({user_id})"
        ),
    )

    # Feature 3: Live Wearable Stream Simulator controls in sidebar
    render_stream_sidebar()

    total_activities = db["activities"].count_documents({})
    workout_count = db["activities"].count_documents({"category": "workout"})
    metric_columns = st.columns(3)
    metric_columns[0].metric("Users", len(users))
    metric_columns[1].metric("Activities", f"{total_activities:,}")
    metric_columns[2].metric("Workouts", f"{workout_count:,}")

    timeline_tab, calories_tab, streaks_tab, geo_tab, schema_tab = st.tabs(
        [
            "Activity timeline",
            "Daily calories",
            "Streak leaderboard",
            "Nearby workouts (Geo)",
            "Schema explorer",
        ]
    )

    with timeline_tab:
        st.subheader("Recent activities")
        activities, latency_ms = get_recent_activities_q2(
            user_id=selected_user_id,
            limit=20,
            db=db,
        )
        st.caption(f"Showing up to 20 newest activities · Query: {latency_ms:.2f} ms")
        if activities:
            st.dataframe(
                pd.json_normalize(activities, sep="."),
                width="stretch",
                hide_index=True,
            )
        else:
            st.info("This user has no activities yet.")

    with calories_tab:
        st.subheader("Daily calories burned")
        daily_summary, latency_ms = get_daily_calorie_rollup_q5(
            user_id=selected_user_id,
            days=30,
            db=db,
        )
        st.caption(f"Last 30 days · Query: {latency_ms:.2f} ms")
        if daily_summary:
            calories_df = pd.DataFrame(daily_summary)
            chart = px.bar(
                calories_df,
                x="date",
                y="total_calories_burned",
                labels={
                    "date": "Date",
                    "total_calories_burned": "Calories burned",
                },
                title="Calories burned per day",
            )
            chart.update_layout(xaxis_title=None, yaxis_title="Calories")
            st.plotly_chart(chart, width="stretch")
            st.dataframe(calories_df, width="stretch", hide_index=True)
        else:
            st.info("No workout calorie data found for this user in the last 30 days.")

    with streaks_tab:
        st.subheader("Current activity streaks")
        leaderboard, latency_ms = get_streak_leaderboard_q6(limit=20, db=db)
        st.caption(f"Top 20 users · Query: {latency_ms:.2f} ms")
        if leaderboard:
            leaderboard_df = pd.DataFrame(leaderboard)
            leaderboard_df.insert(0, "rank", range(1, len(leaderboard_df) + 1))
            st.dataframe(
                leaderboard_df,
                width="stretch",
                hide_index=True,
                column_config={
                    "current_streak": st.column_config.NumberColumn(
                        "Current streak (days)", format="%d"
                    ),
                    "longest_streak": st.column_config.NumberColumn(
                        "Longest streak (days)", format="%d"
                    ),
                },
            )
        else:
            st.info("No user streaks found.")

    # Feature 2: 2dsphere Geospatial Nearby Workouts Search
    with geo_tab:
        st.subheader("Nearby workouts (2dsphere geospatial search)")
        c1, c2, c3, c4 = st.columns([2, 1, 1, 1.5])

        with c1:
            selected_city = st.selectbox(
                "City center",
                options=list(CITY_PRESETS.keys()) + ["Custom coordinates"],
                index=0,
            )

        if selected_city != "Custom coordinates":
            default_lon, default_lat = CITY_PRESETS[selected_city]
        else:
            default_lon, default_lat = 6.6147, 36.3650

        with c2:
            lon = st.number_input("Longitude", value=default_lon, format="%.4f")
        with c3:
            lat = st.number_input("Latitude", value=default_lat, format="%.4f")
        with c4:
            radius_km = st.slider("Radius (km)", min_value=1.0, max_value=100.0, value=15.0, step=1.0)

        activity_filter = st.selectbox(
            "Filter by activity type",
            options=["All", "running", "cycling", "hiit", "walking", "strength_training", "trail_running"],
        )
        chosen_type = None if activity_filter == "All" else activity_filter

        nearby_workouts, geo_latency_ms = find_nearby_workouts(
            lon=lon,
            lat=lat,
            radius_km=radius_km,
            activity_type=chosen_type,
            limit=30,
            db=db,
        )
        st.caption(
            f"Found {len(nearby_workouts)} workouts within {radius_km:.0f} km of "
            f"[{lon:.4f}, {lat:.4f}] · Query: {geo_latency_ms:.2f} ms"
        )

        if nearby_workouts:
            map_points = []
            table_rows = []
            for item in nearby_workouts:
                coords = (item.get("location") or {}).get("coordinates")
                if isinstance(coords, list) and len(coords) == 2:
                    map_points.append({"lon": coords[0], "lat": coords[1]})
                row = {k: v for k, v in item.items() if k != "location"}
                table_rows.append(row)

            if map_points:
                st.map(pd.DataFrame(map_points))

            st.dataframe(pd.DataFrame(table_rows), width="stretch", hide_index=True)
        else:
            st.info("No workouts found inside this radius. Try increasing the radius or choosing another city.")

    # Feature 1: Dynamic Polymorphic Schema Profiler
    with schema_tab:
        st.subheader("Polymorphic schema explorer")
        schema, latency_ms = profile_collection_schema(sample_limit=5000, db=db)
        st.caption(
            f"Analyzed {schema['total_documents_analyzed']:,} activities · "
            f"Query: {latency_ms:.2f} ms"
        )

        fields_column, devices_column = st.columns(2)
        with fields_column:
            st.markdown("**Field presence across activities**")
            if schema["fields"]:
                st.dataframe(
                    pd.DataFrame(schema["fields"]),
                    width="stretch",
                    hide_index=True,
                )
            else:
                st.info("No activity fields to display.")

        with devices_column:
            st.markdown("**Fields by device type**")
            if schema["device_schemas"]:
                device_rows = [
                    {
                        "device_type": device["device_type"],
                        "field_count": device["field_count"],
                        "fields": ", ".join(device["fields"]),
                    }
                    for device in schema["device_schemas"]
                ]
                st.dataframe(
                    pd.DataFrame(device_rows),
                    width="stretch",
                    hide_index=True,
                )
            else:
                st.info("No device-specific schemas found.")

        st.markdown("**Sample activity records**")
        sample_activities = list(
            db["activities"]
            .find({}, {"_id": 0})
            .sort("timestamp", -1)
            .limit(12)
        )
        if sample_activities:
            st.dataframe(
                pd.json_normalize(sample_activities, sep="."),
                width="stretch",
                hide_index=True,
            )
        else:
            st.info("No activities found.")

        st.divider()
        st.markdown("**Insert a new device activity**")
        with st.form("new_device_activity"):
            device_type = st.text_input("Device type", value="experimental_band_v1")
            activity_type = st.text_input("Activity type", value="recovery_scan")
            extra_fields_json = st.text_area(
                "Additional fields (JSON object)",
                value='{"hrv_ms": 52, "spo2_pct": 98.2, "sensor_revision": "x1"}',
                help="Add device-specific fields to demonstrate schema flexibility.",
            )
            submitted = st.form_submit_button("Insert activity")

        if submitted:
            if not device_type.strip() or not activity_type.strip():
                st.error("Device type and activity type are required.")
            else:
                try:
                    extra_fields: Any = json.loads(extra_fields_json)
                except json.JSONDecodeError as exc:
                    st.error(f"Additional fields must be valid JSON: {exc.msg}")
                else:
                    if not isinstance(extra_fields, dict):
                        st.error("Additional fields must be a JSON object.")
                    else:
                        reserved_fields = {
                            "_id",
                            "activity_id",
                            "activity_type",
                            "category",
                            "device_type",
                            "timestamp",
                            "user_id",
                        }
                        conflicts = sorted(reserved_fields.intersection(extra_fields))
                        if conflicts:
                            st.error(
                                "These fields are set by the form and can’t be overridden: "
                                + ", ".join(conflicts)
                            )
                        else:
                            payload = {
                                **extra_fields,
                                "user_id": selected_user_id,
                                "category": "workout",
                                "activity_type": activity_type.strip(),
                                "device_type": device_type.strip(),
                            }
                            result, latency_ms = ingest_activity_q1(payload, db=db)
                            st.success(
                                f"Activity inserted for {selected_user_id} "
                                f"in {latency_ms:.2f} ms."
                            )
                            st.json(result["activity"])


if __name__ == "__main__":
    main()