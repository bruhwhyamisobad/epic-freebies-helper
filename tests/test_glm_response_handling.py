import json
from types import SimpleNamespace

from pydantic import BaseModel

from extensions.llm_adapter import _GLMAsyncModels, _strip_reasoning


class ExampleCoordinate(BaseModel):
    x: int
    y: int


class ExampleResponse(BaseModel):
    challenge_prompt: str
    points: list[ExampleCoordinate]


def test_glm_system_prompt_includes_complete_pydantic_json_schema():
    models = _GLMAsyncModels(settings=SimpleNamespace(), storage={})
    config = SimpleNamespace(
        response_schema=ExampleResponse,
        system_instruction="Solve the challenge.",
    )
    contents = [
        SimpleNamespace(
            role="user",
            parts=[SimpleNamespace(text="Find the matching objects.")],
        )
    ]

    messages = models._build_messages(contents, config)

    assert messages[0]["role"] == "system"
    prompt = messages[0]["content"]
    assert "exact property names and types" in prompt
    assert "JSON Schema:" in prompt
    schema_text = prompt.split("JSON Schema:\n", 1)[1]
    assert json.loads(schema_text) == ExampleResponse.model_json_schema()


def test_glm_extract_text_removes_reasoning_before_json_parsing():
    models = _GLMAsyncModels(settings=SimpleNamespace(), storage={})
    expected = '{"challenge_prompt":"select the object","points":[{"x":12,"y":34}]}'

    extracted = models._extract_text(
        {
            "choices": [
                {
                    "message": {
                        "content": (
                            "<think>I should inspect the image carefully.</think>\n"
                            + expected
                        )
                    }
                }
            ]
        }
    )

    assert extracted == expected
    assert json.loads(extracted)["points"][0] == {"x": 12, "y": 34}


def test_glm_extract_text_handles_multiple_reasoning_tag_names():
    models = _GLMAsyncModels(settings=SimpleNamespace(), storage={})
    expected = '{"challenge_prompt":"done","points":[]}'
    content = (
        "<analysis>first thought</analysis>\n"
        "<reasoning>second thought</reasoning>\n"
        "<thinking>third thought</thinking>\n"
        + expected
    )

    assert models._extract_text(
        {"choices": [{"message": {"content": content}}]}
    ) == expected


def test_glm_unterminated_reasoning_block_does_not_reach_parser():
    assert _strip_reasoning(
        'prefix\n<think>unfinished private reasoning and partial output'
    ) == "prefix"


def test_glm_plain_json_is_unchanged():
    payload = '{"challenge_prompt":"select","points":[{"x":1,"y":2}]}'
    assert _strip_reasoning(payload) == payload
