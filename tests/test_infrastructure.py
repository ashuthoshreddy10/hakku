"""Static checks on template.yaml and the state machine: log groups (C1), model-call timeouts and
retries (W1), Bedrock Mantle permissions and model defaults, media limits. No AWS calls."""
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


class Loader(yaml.SafeLoader):
    pass


def _tag(loader, suffix, node):  # keep CloudFormation short tags as plain data
    if isinstance(node, yaml.ScalarNode):
        return {suffix: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {suffix: loader.construct_sequence(node, deep=True)}
    return {suffix: loader.construct_mapping(node, deep=True)}


Loader.add_multi_constructor("!", _tag)
TEMPLATE = yaml.load((ROOT / "template.yaml").read_text(), Loader=Loader)
RES = TEMPLATE["Resources"]
FUNCTIONS = {k: v for k, v in RES.items() if v["Type"] == "AWS::Serverless::Function"}
ASL = json.loads((ROOT / "statemachine/case_pipeline.asl.json").read_text())


@pytest.mark.parametrize("name", sorted(FUNCTIONS))
def test_every_function_has_its_own_log_group_created_first(name):
    fn = FUNCTIONS[name]
    fn_name = fn["Properties"]["FunctionName"]["Sub"]
    group = RES[fn["DependsOn"]]
    assert group["Type"] == "AWS::Logs::LogGroup"
    assert group["Properties"]["LogGroupName"]["Sub"] == f"/aws/lambda/{fn_name}"  # Lambda's own name
    assert group["Properties"]["RetentionInDays"] == 3
    assert group["DeletionPolicy"] == "Delete" and group["UpdateReplacePolicy"] == "Delete"
    assert "${Stage}" in fn_name and len(fn_name.replace("${Stage}", "pilot")) <= 64


def test_log_groups_do_not_reference_functions():
    groups = [v for v in RES.values() if v["Type"] == "AWS::Logs::LogGroup"]
    assert len(groups) == len(FUNCTIONS)
    assert "Function" not in json.dumps(groups)  # no Ref/GetAtt back to a function: no cycle


@pytest.mark.parametrize("name", ["ExtractFunction", "DraftFunction"])
def test_model_steps_have_room_for_the_time_budget(name):
    import bedrock
    timeout = FUNCTIONS[name]["Properties"]["Timeout"]
    assert timeout == 300 and timeout > 2 * bedrock.MODEL_BUDGET


def _states(asl):
    for k, v in asl["States"].items():
        yield k, v
        for b in v.get("Branches", []):
            yield from _states(b)


@pytest.mark.parametrize("state", ["Extract", "Draft"])
def test_model_steps_are_not_rerun_after_their_code_has_started(state):
    s = dict(_states(ASL))[state]
    errors = {e for r in s.get("Retry", []) for e in r["ErrorEquals"]}
    assert errors and all(e.startswith("Lambda.") for e in errors)  # service errors only, never TaskFailed/ALL
    assert s["TimeoutSeconds"] > FUNCTIONS[f"{state}Function"]["Properties"]["Timeout"]
    assert s["Catch"]  # failures still go to manual entry / the caseworker queue


MODEL = "qwen.qwen3-vl-235b-a22b-instruct"
MODEL_PARAM = {"ExtractFunction": "ExtractModelId", "DraftFunction": "DraftModelId"}


def _statements(fn):
    return [st for p in FUNCTIONS[fn]["Properties"]["Policies"] if isinstance(p, dict)
            for st in p.get("Statement", [])]


@pytest.mark.parametrize("name", ["ExtractFunction", "DraftFunction"])
def test_model_permission_is_mantle_create_inference_pinned_to_the_configured_model(name):
    stmts = [st for st in _statements(name) if any("bedrock" in a for a in st["Action"])]
    assert len(stmts) == 1
    st = stmts[0]
    assert st["Effect"] == "Allow" and st["Action"] == ["bedrock-mantle:CreateInference"]
    # this account's Mantle projects in this Region; never "*", never another account or Region
    assert st["Resource"] == {"Sub": "arn:${AWS::Partition}:bedrock-mantle:${AWS::Region}:${AWS::AccountId}:project/*"}
    cond = st["Condition"]["StringLike"]["bedrock-mantle:Model"]["If"]
    param = MODEL_PARAM[name]
    assert cond[0] == "HasFallbackModel"
    suffix = {"Sub": "*/${" + param + "}"}
    assert cond[1] == [{"Ref": param}, suffix, {"Ref": "FallbackModelId"}, {"Sub": "*/${FallbackModelId}"}]
    assert cond[2] == [{"Ref": param}, suffix]


def test_no_bedrock_runtime_or_broad_model_permissions_remain():
    text = json.dumps(RES)
    assert "bedrock:InvokeModel" not in text and "inference-profile" not in text
    assert "foundation-model" not in text and "anthropic" not in text and "nova" not in text
    for name in FUNCTIONS:
        for st in _statements(name):
            assert not any(a in ("*", "bedrock-mantle:*", "bedrock:*") for a in st["Action"]), name
    others = [n for n in FUNCTIONS if n not in MODEL_PARAM]
    assert all("bedrock" not in json.dumps(FUNCTIONS[n]["Properties"].get("Policies", [])) for n in others)


def test_model_defaults_are_the_verified_mantle_model_with_no_assumed_fallback():
    p = TEMPLATE["Parameters"]
    assert p["ExtractModelId"]["Default"] == MODEL and p["DraftModelId"]["Default"] == MODEL
    assert p["FallbackModelId"]["Default"] == ""  # only tried when explicitly configured
    assert TEMPLATE["Conditions"]["HasFallbackModel"] == {"Not": [{"Equals": [{"Ref": "FallbackModelId"}, ""]}]}
    import re
    for k in ("ExtractModelId", "DraftModelId", "FallbackModelId"):
        pattern = p[k]["AllowedPattern"]
        assert re.fullmatch(pattern, MODEL) and not re.fullmatch(pattern, 'x" , "*') and not re.fullmatch(pattern, "*")
    assert re.fullmatch(p["FallbackModelId"]["AllowedPattern"], "")
    assert "nova" not in json.dumps(p).lower() and "apac" not in json.dumps(p).lower()


def test_extract_media_limits_are_configured_and_within_code_bounds():
    env = FUNCTIONS["ExtractFunction"]["Properties"]["Environment"]["Variables"]
    assert env["EXTRACT_MODEL_ID"] == {"Ref": "ExtractModelId"} and env["FALLBACK_MODEL_ID"] == {"Ref": "FallbackModelId"}
    assert int(env["PDF_MAX_PAGES"]) == 5 and int(env["PDF_RENDER_DPI"]) == 150
    assert int(env["IMAGE_MAX_SIDE"]) == 1600 and int(env["MODEL_MAX_REQUEST_BYTES"]) == 8 * 1024 * 1024


def test_core_layer_packages_the_pdf_and_image_libraries():
    reqs = (ROOT / "layers/hakku_core/requirements.txt").read_text().split()
    assert "pypdfium2==5.15.2" in reqs and "pillow==13.0.0" in reqs and "PyYAML==6.0.3" in reqs
    assert not any(r.lower().startswith(("pymupdf", "fitz")) for r in reqs)  # AGPL: not used
    assert RES["CoreLayer"]["Metadata"]["BuildMethod"] == "python3.13"
    assert RES["CoreLayer"]["Properties"]["CompatibleArchitectures"] == ["arm64"]
