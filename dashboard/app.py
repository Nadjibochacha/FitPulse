import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from database import get_db
from queries.analytics_queries import (
    get_daily_calorie_rollup_q5,
    get_recent_activities_q2,
    profile_collection_schema,
)
from queries.queries import get_streak_leaderboard_q6, ingest_activity_q1


@st.cache_resource
def get_dashboard_db():
    return get_db()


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

    total_activities = db["activities"].count_documents({})
    workout_count = db["activities"].count_documents({"category": "workout"})
    metric_columns = st.columns(3)
    metric_columns[0].metric("Users", len(users))
    metric_columns[1].metric("Activities", f"{total_activities:,}")
    metric_columns[2].metric("Workouts", f"{workout_count:,}")

    timeline_tab, calories_tab, streaks_tab, schema_tab = st.tabs(
        ["Activity timeline", "Daily calories", "Streak leaderboard", "Schema explorer"]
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
