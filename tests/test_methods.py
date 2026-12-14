import json

import pytest
from robolab_methods import Method

from robotics_viz.methods import methods


@pytest.mark.parametrize("method", methods(), ids=lambda m: m.name)
@pytest.mark.parametrize("vertices", [2, 13, 30])
def test_fixed_budget(method: Method, vertices: int) -> None:
    config = {"vertices": vertices, "samples": 30}
    result = method.run(1, config)
    assert result == method.run(1, config)
    full = methods()[0].run(1, {"vertices": 30, "samples": 30})
    assert result["indices"] == sorted(set(result["indices"]))
    assert len(result["indices"]) == vertices
    assert result["indices"][0] == 0 and result["indices"][-1] == 29
    assert result["geometry"] == [full["geometry"][i] for i in result["indices"]]
    metrics = result.pop("metrics")
    assert metrics["payload_bytes"] == len(json.dumps(result, separators=(",", ":")).encode())
    assert 0 <= metrics["rmse_m"] <= metrics["max_error_m"]
    assert (metrics["max_error_m"] == 0) == (vertices == 30)


def test_adaptive_preserves_turns() -> None:
    uniform, _, adaptive = methods()
    assert (
        adaptive.run(41, {})["metrics"]["max_error_m"]
        < uniform.run(41, {})["metrics"]["max_error_m"]
    )
    assert adaptive.run(41, {})["geometry"] != adaptive.run(42, {})["geometry"]


@pytest.mark.parametrize(
    "config",
    [
        {"other": 1},
        {"vertices": 1},
        {"samples": 8, "vertices": 9},
        {"vertices": 257},
        {"samples": 4097},
        {"samples": 30.0},
        {"vertices": True},
    ],
)
def test_invalid(config: dict) -> None:
    with pytest.raises(ValueError):
        methods()[0].run(1, config)
