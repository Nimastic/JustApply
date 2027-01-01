"""Offline regression tests. Run python -B -m unittest test_listings from JustApply."""

from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup

import daily_scraper
from boards import PUBLIC_API
from listings import SOURCES, api_jobs, is_role, rendered_jobs, rendered_url, snapshot
from notify import LIMIT, chunks

JOB_ID = "6ed76ce8-4156-4b60-b120-403538bd66cd"
NOW = datetime(2027, 1, 1, 11, tzinfo=timezone.utc)


def trader(job_id=8617344002, kind="Summer Internship"):
    return api_jobs("Jane Street", {"jobs": [{
        "title": "Quantitative Trader", "id": job_id,
        "metadata": [{"name": "Employment Type", "value": kind}],
        "location": {"name": "New York"},
        "absolute_url": "https://untrusted.invalid/private?token=secret",
    }]})[0]


class ListingTests(TestCase):
    def test_campus_titles_are_not_global_exclusions(self):
        for title in ("SWE Intern", "2027 Software Engineering Internship",
                      "Software Engineer, University Graduate", "New Grad - C++ Developer",
                      "Quantitative Researcher", "Software Engineer, International Payments"):
            self.assertTrue(is_role(title), title)
        for line in ("Students and New Grads", "Internships", "Cookie settings", "Privacy Software"):
            self.assertFalse(is_role(line), line)

    def test_greenhouse_metadata_distinguishes_identical_titles(self):
        internship = trader()
        self.assertEqual(internship["role"], "Quantitative Trader - Summer Internship")
        self.assertEqual(internship["location"], "New York")
        self.assertEqual(internship["url"], "https://www.janestreet.com/join-jane-street/apply/8617344002/")
        self.assertIn("New Grad", trader(8573523002, "Full-Time: New Grad")["role"])
        self.assertIn("Experienced", trader(4794171002, "Full-Time: Experienced")["role"])
        jobs = api_jobs("DRW", {"jobs": [{"id": 123456, "title": "Software Developer"},
                                          {"id": "../private", "title": "SWE Intern"}]})
        self.assertEqual([j["url"] for j in jobs], ["https://job-boards.greenhouse.io/drweng/jobs/123456"])

    def test_ashby_and_lever(self):
        self.assertLessEqual(PUBLIC_API.keys(), SOURCES.keys())
        row = {"title": "Software Engineer", "employmentType": "Intern",
               "jobUrl": "https://jobs.ashbyhq.com/openai/" + JOB_ID + "?utm_source=test",
               "location": "London", "secondaryLocations": [{"location": "Singapore"}]}
        jobs = api_jobs("OpenAI", {"jobs": [row, {**row, "isListed": False}]})
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["url"], "https://jobs.ashbyhq.com/openai/" + JOB_ID)
        self.assertEqual(jobs[0]["location"], "London, Singapore")
        self.assertIn("Internship", jobs[0]["role"])
        lever = api_jobs("Palantir", [{"text": "Deployment Engineer", "id": JOB_ID,
                                       "categories": {"location": "Singapore"}}])[0]
        self.assertEqual(lever["url"], "https://jobs.lever.co/palantir/" + JOB_ID)

    def test_only_direct_links_on_watched_hosts(self):
        for url in ("javascript:alert(1)", "//evil.invalid/jobs/12456", "https://127.0.0.1/jobs/12456",
                    "http://www.amazon.jobs/jobs/12456", "https://www.amazon.jobs@evil.invalid/jobs/12345",
                    "/jobs/redirect/123456", "/en/search", "/careers/", "/jobs/9999%2fsecret"):
            self.assertIsNone(rendered_url("Amazon SG", url), url)
        soup = BeautifulSoup("""
            <a href="/en/jobs/123456/test?utm_source=site"><span>Software Engineer</span><b>SG</b></a>
            <a href="/en/jobs/123456/test">Software Engineer</a>
            <a href="/en/search">Data Scientist</a>
            <a href="https://unrelated.invalid/jobs/123456">Data Scientist</a>
        """, "html.parser")
        jobs = rendered_jobs("Amazon SG", soup)
        self.assertEqual([j["url"] for j in jobs], ["https://www.amazon.jobs/en/jobs/123456/test"])
        self.assertEqual(jobs[0]["board"], SOURCES["Amazon SG"])

    def test_rollover_retains_failures_without_fabricating_freshness(self):
        old = snapshot({"Jane Street": [trader(), trader(), trader(222222)]}, now=NOW)
        self.assertEqual(old["version"], 1)
        self.assertEqual(len(old["jobs"]), 2)
        for failed in ({}, {"Jane Street": []}):
            self.assertEqual(snapshot(failed, old["jobs"], NOW + timedelta(days=1))["jobs"], old["jobs"])
            self.assertFalse(snapshot(failed, old["jobs"], NOW + timedelta(days=8))["jobs"])
        fresh = snapshot({"Jane Street": [trader()]}, old["jobs"], NOW + timedelta(days=2))
        self.assertEqual(len(fresh["jobs"]), 1)
        self.assertEqual(fresh["jobs"][0]["firstSeen"], old["generatedAt"])
        self.assertEqual(fresh["jobs"][0]["lastSeen"], "2027-01-03T11:00:00Z")

    def test_process_baseline_and_api_alerts_if_browser_missing(self):
        previous = snapshot({"Jane Street": [trader()]}, now=NOW)
        names = ["Amazon SG", "Jane Street", "DRW"]
        results = {"Jane Street": [trader(), trader(8573523002, "Full-Time: New Grad")],
                   "DRW": api_jobs("DRW", {"jobs": [{"id": 23456, "title": "SWE Intern"}]})}
        with patch.object(daily_scraper, "BOARDS", [(n, SOURCES[n]) for n in names]), \
             patch.object(daily_scraper, "FEED", Mock(read_text=lambda **kw: daily_scraper.json.dumps(previous))), \
             patch.object(daily_scraper, "setup_selenium", side_effect=RuntimeError("offline")), \
             patch.object(daily_scraper, "public_boards", return_value=results), \
             patch.object(daily_scraper, "write_feed") as write_feed, \
             patch.object(daily_scraper, "write_reports") as reports:
            daily_scraper.process_boards()
            self.assertEqual(len(write_feed.call_args.args[0]["jobs"]), 3)
            alerts, baselines, failures = reports.call_args.args
            self.assertEqual(len(alerts), 1)
            self.assertIn("+ Quantitative Trader - New Grad", alerts[0])
            self.assertEqual(baselines, ["DRW"])
            self.assertEqual(failures, ["Amazon SG"])

    def test_long_telegram_alerts_are_split_on_complete_lines(self):
        rows = [str(i) + " Software Engineer & " * 16 for i in range(12)]
        alert = daily_scraper.role_alert("Jane Street", SOURCES["Jane Street"], [], rows)
        parts = chunks(alert)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(part) <= LIMIT for part in parts))
        self.assertEqual("\n".join(parts), alert)
