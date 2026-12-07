import json

from observe import CHUNK_CHARS, Observer
from scripts.collect_obs import stitch


class RecordingLogger:
    def __init__(self):
        self.rows = []

    def info(self, message, extra):
        # Application Insights returns every custom dimension as a string.
        self.rows.append({"message": message, **{k: str(v) for k, v in extra.items()}})


def round_trip(event: str, payload: dict) -> dict:
    observer = Observer(stdout=False, sink=False)
    observer._logger = RecordingLogger()
    observer.emit(event, payload=payload, round=1)
    [stitched] = stitch(observer._logger.rows)
    return stitched


def test_single_chunk_json_payload_survives_as_json():
    tool_result = json.dumps({"report_id": "EXP-2026-1234", "receipt": True, "x": None})
    stitched = round_trip("tool_call", {"result": tool_result})
    assert stitched["payload_result"] == {"report_id": "EXP-2026-1234", "receipt": True, "x": None}
    assert stitched["payload_result_complete"] is True
    assert stitched["round"] == 1


def test_multi_chunk_payload_and_plain_text():
    long_text = "経費" * CHUNK_CHARS
    stitched = round_trip("request_end", {"answer": long_text, "tools": [{"name": "a"}] * 3})
    assert stitched["payload_answer"] == long_text
    assert stitched["payload_tools"] == [{"name": "a"}] * 3
