"""Static checks on template.yaml and the state machine: log groups (C1), model-call timeouts and
retries (W1), and Bedrock permissions (S1). No AWS calls."""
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


def test_bedrock_permissions_are_nova_and_profiles_only():
    for name in ("ExtractFunction", "DraftFunction"):
        stmts = [st for p in FUNCTIONS[name]["Properties"]["Policies"] if isinstance(p, dict)
                 for st in p.get("Statement", [])]
        bedrock = [st for st in stmts if "bedrock:InvokeModel" in st["Action"]]
        assert len(bedrock) == 1
        res = json.dumps(bedrock[0]["Resource"])
        assert "anthropic" not in res
        assert "foundation-model/amazon.nova-*" in res and "inference-profile/*" in res


def test_model_ids_are_unchanged():
    p = TEMPLATE["Parameters"]
    assert p["ExtractModelId"]["Default"] == "apac.amazon.nova-pro-v1:0"
    assert p["DraftModelId"]["Default"] == "apac.amazon.nova-pro-v1:0"
    assert p["FallbackModelId"]["Default"] == "apac.amazon.nova-lite-v1:0"
