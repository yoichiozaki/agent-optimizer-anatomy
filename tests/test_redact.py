from scripts.redact import REDACTED, redact

CONNECTION = "InstrumentationKey=00000000-1111-2222-3333-444444444444;IngestionEndpoint=https://example.invalid/"


def test_redacts_secret_env_vars_in_both_shapes():
    definition = {
        "environment_variables": {
            "OBS_APPLICATIONINSIGHTS_CONNECTION_STRING": CONNECTION,
            "OPTIMIZATION_CANDIDATE_ID": "cand_123",
        },
        "env": [{"name": "SOME_API_KEY", "value": "abc"}, {"name": "OBS_RUN_TAG", "value": "run-a"}],
    }
    cleaned = redact(definition)
    assert cleaned["environment_variables"]["OBS_APPLICATIONINSIGHTS_CONNECTION_STRING"] == REDACTED
    assert cleaned["environment_variables"]["OPTIMIZATION_CANDIDATE_ID"] == "cand_123"
    assert cleaned["env"] == [{"name": "SOME_API_KEY", "value": REDACTED}, {"name": "OBS_RUN_TAG", "value": "run-a"}]


def test_redacts_connection_strings_inside_free_text():
    cleaned = redact({"note": f"sink={CONNECTION}", "tokens": {"input_tokens": 10}})
    assert "00000000-1111" not in cleaned["note"]
    assert cleaned["tokens"] == {"input_tokens": 10}
