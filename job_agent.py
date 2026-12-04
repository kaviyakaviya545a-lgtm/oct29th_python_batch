
import streamlit as st
import pandas as pd
import webbrowser
from urllib.parse import quote_plus
from pathlib import Path

# Application settings
st.set_page_config(
    page_title="AI Job Search Agent",
    page_icon="🤖",
    layout="wide"
)

FILE = Path("job_applications.csv")

# Load saved jobs
def load_jobs():
    if FILE.exists():
        return pd.read_csv(FILE)
    return pd.DataFrame(columns=[
        "Company", "Job Title", "Location",
        "Platform", "Job Link", "Status"
    ])

# Save jobs
def save_jobs(data):
    data.to_csv(FILE, index=False)

# Main heading
st.title("🤖 AI Job Search Agent")
st.subheader("LinkedIn + Naukri Job Finder")

st.success("Python Job Agent is running!")

# Job search inputs
st.header("Search Your Jobs")

job_title = st.text_input(
    "Enter Job Title",
    placeholder="Python Developer"
)

skills = st.text_input(
    "Enter Skills",
    placeholder="Python, SQL, Django"
)

location = st.text_input(
    "Enter Location",
    placeholder="Bangalore"
)

# Search function
if st.button("🔍 Search Jobs", type="primary"):

    if job_title and location:

        search_text = quote_plus(
            job_title + " " + skills + " " + location
        )

        linkedin_url = (
            "https://www.linkedin.com/jobs/search/?keywords="
            + search_text
        )

        naukri_url = (
            "https://www.naukri.com/"
            + quote_plus(job_title.replace(" ", "-"))
            + "-jobs-in-"
            + quote_plus(location.replace(" ", "-"))
        )

        st.subheader("Job Search Results")

        st.markdown(
            f"[Search LinkedIn Jobs]({linkedin_url})"
        )

        st.markdown(
            f"[Search Naukri Jobs]({naukri_url})"
        )

        st.info(
            "Open the links to view matching job listings."
        )

    else:
        st.warning("Please enter Job Title and Location.")

# Job application tracker
st.divider()

st.header("📋 Job Application Tracker")

jobs = load_jobs()

with st.form("job_form"):

    company = st.text_input("Company Name")
    title = st.text_input("Job Title")
    job_location = st.text_input("Job Location")

    platform = st.selectbox(
        "Platform",
        ["LinkedIn", "Naukri", "Other"]
    )

    job_link = st.text_input("Job Link")

    status = st.selectbox(
        "Application Status",
        ["Not Applied", "Applied", "Interview", "Rejected", "Selected"]
    )

    submitted = st.form_submit_button("Save Job")

    if submitted:

        if company and title:

            new_job = pd.DataFrame([{
                "Company": company,
                "Job Title": title,
                "Location": job_location,
                "Platform": platform,
                "Job Link": job_link,
                "Status": status
            }])

            jobs = pd.concat(
                [jobs, new_job],
                ignore_index=True
            )

            save_jobs(jobs)

            st.success("Job saved successfully!")

        else:
            st.warning("Enter company name and job title.")

# Display saved applications
st.subheader("Saved Job Applications")

jobs = load_jobs()

if not jobs.empty:

    st.dataframe(jobs, use_container_width=True)

    csv = jobs.to_csv(index=False).encode("utf-8")

    st.download_button(
        "Download Job Report",
        data=csv,
        file_name="job_applications.csv",
        mime="text/csv"
    )

    st.write("Total Jobs:", len(jobs))

else:
    st.info("No jobs saved yet.")
