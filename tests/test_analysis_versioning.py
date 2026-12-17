from analysis.versioning import build

REPORT = build()


def test_a_versions_code_hash_is_the_zip_azd_uploaded():
    for row in REPORT["versions"]:
        assert row["zip_sha256_is_content_hash"]
        # Every entry carries the zero DOS time, so the hash depends on the files alone.
        assert row["zip_entry_times"] == ["1980-00-00T00:00:00"]


def test_versions_match_commits_except_for_files_git_does_not_decide():
    commits = {row["version"]: row["same_tracked_content_as"] for row in REPORT["versions"]}
    assert commits == {"1": ["2cc7792"], "2": ["44c73f2"], "3": ["44c73f2"], "4": ["014b09d"]}
    for row in REPORT["versions"]:
        assert row["not_tracked"] == ["obs.local.json"]
        assert row["tracked_not_shipped"] == [".env.example"]
    two, three = REPORT["versions"][1:3]
    assert two["obs_local_json"] != three["obs_local_json"]


def test_drafts_ran_the_code_of_the_version_each_job_targeted():
    assert REPORT["jobs"]["run-a"]["target_version"] == "3"
    assert REPORT["jobs"]["run-a"]["drafts"] == 10
    assert REPORT["jobs"]["run-b"]["drafts"] == 2
    assert all(job["drafts_run_target_code"] for job in REPORT["jobs"].values())


def test_the_two_runs_scored_different_forms_of_the_baseline():
    loads = REPORT["baseline_loads"]
    assert (loads["run-a"]["source"], loads["run-b"]["source"]) == ("resolver", "local")
    assert loads["run-a"]["container_metadata_yaml"]["matches"] == "as_written"
    assert loads["run-b"]["container_metadata_yaml"]["matches"] == "rewritten"
    assert "temperature: 0" in REPORT["metadata_yaml"]["as_written"]["text"]
    assert "temperature" not in REPORT["metadata_yaml"]["rewritten"]["text"]
    assert loads["differing_fingerprints"] == ["config", "tools", "tools_schema"]
