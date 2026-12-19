from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.workflow_import import (
    WorkflowImportError,
    import_workflow,
    overlay_candidate,
)
from app.workflows import Profile, build_workflow

FIXTURES = Path(__file__).parent / "fixtures"
DEFINITIONS = json.loads(
    (FIXTURES / "workflow_import_nodes.json").read_text(encoding="utf-8")
)


def test_imports_comfy_api_graph_and_detects_supported_input():
    result = import_workflow(
        FIXTURES / "workflow_import_api.json",
        DEFINITIONS,
    )

    assert result.format == "api"
    assert result.nodes == ("1", "2", "3")
    assert result.graph["3"]["inputs"]["model"] == ["2", 0]
    assert [item.as_dict() for item in result.inputs] == [{
        "id": "1:image",
        "node_id": "1",
        "name": "image",
        "kind": "image",
        "required": True,
    }]
    assert result.overlay_handoff == {
        "enabled": False,
        "executable": False,
        "install_requested": False,
        "requires_server_policy": True,
        "requires_profile_validation": True,
    }


def test_common_enum_widget_encoding_uses_authoritative_choices():
    result = import_workflow(
        FIXTURES / "workflow_import_ui.json",
        DEFINITIONS,
    )

    assert result.graph["1"]["inputs"]["ckpt_name"] == "public.safetensors"


def test_imports_ui_graph_using_runtime_definition_order():
    result = import_workflow(
        FIXTURES / "workflow_import_ui.json",
        DEFINITIONS,
    )

    assert result.format == "ui"
    assert result.graph["1"]["inputs"] == {
        "ckpt_name": "public.safetensors",
    }
    assert result.graph["2"]["inputs"] == {
        "seed": 7,
        "steps": 20,
        "cfg": 6.5,
        "sampler_name": "euler",
        "scheduler": "normal",
        "denoise": 1.0,
        "model": ["1", 0],
    }
    assert result.inputs == ()
    assert any(
        item.code == "WORKFLOW_INPUTS_NONE"
        for item in result.diagnostics
    )


def test_ui_link_metadata_must_match_runtime_slot():
    source = json.loads(
        (FIXTURES / "workflow_import_ui.json").read_text(encoding="utf-8")
    )
    source["nodes"][1]["inputs"][0]["name"] = "seed"

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(source, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_UI_LINK_METADATA_MISMATCH"


def test_ui_descriptor_slot_is_independent_of_runtime_parameter_order():
    definitions = {
        **DEFINITIONS,
        "MixedOrder": {
            "input": {
                "required": {
                    "label": ["STRING"],
                    "model": ["MODEL"],
                }
            },
            "input_order": {"required": ["label", "model"]},
        },
    }
    source = {
        "nodes": [
            {
                "id": 1,
                "type": "CheckpointLoaderSimple",
                "inputs": [],
                "widgets_values": ["public.safetensors"],
            },
            {
                "id": 2,
                "type": "MixedOrder",
                "inputs": [{
                    "name": "model",
                    "type": "MODEL",
                    "link": 8,
                }],
                "widgets_values": ["caption"],
            },
        ],
        "links": [[8, 1, 0, 2, 0, "MODEL"]],
    }

    result = import_workflow(source, definitions)

    assert result.graph["2"]["inputs"] == {
        "label": "caption",
        "model": ["1", 0],
    }


def test_ui_descriptor_link_without_link_record_is_rejected():
    source = json.loads(
        (FIXTURES / "workflow_import_ui.json").read_text(encoding="utf-8")
    )
    source["links"] = []

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(source, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_UI_LINK_REFERENCE_MISSING"


def test_ui_bypass_mode_is_explicitly_rejected():
    source = json.loads(
        (FIXTURES / "workflow_import_ui.json").read_text(encoding="utf-8")
    )
    source["nodes"][1]["mode"] = 4

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(source, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_UI_MODE_UNSUPPORTED"


def test_category_input_order_controls_same_type_widgets():
    definitions = {
        **DEFINITIONS,
        "OrderedStrings": {
            "input": {
                "required": {
                    "first": ["STRING"],
                    "second": ["STRING"],
                }
            },
            "input_order": {"required": ["second", "first"]},
        },
    }
    source = {
        "nodes": [{
            "id": 1,
            "type": "OrderedStrings",
            "inputs": [],
            "widgets_values": ["second-value", "first-value"],
        }],
        "links": [],
    }

    result = import_workflow(source, definitions)
    assert result.graph["1"]["inputs"] == {
        "second": "second-value",
        "first": "first-value",
    }


def test_malformed_category_input_order_is_rejected():
    definitions = {
        **DEFINITIONS,
        "BadOrder": {
            "input": {
                "required": {
                    "first": ["STRING"],
                    "second": ["STRING"],
                }
            },
            "input_order": {"required": ["second"]},
        },
    }
    source = {
        "nodes": [{
            "id": 1,
            "type": "BadOrder",
            "inputs": [],
            "widgets_values": ["one", "two"],
        }],
        "links": [],
    }

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(source, definitions)

    assert exc.value.code == "NODE_DEFINITION_INPUT_ORDER_INVALID"


def test_ui_duplicate_link_ids_are_rejected():
    source = json.loads(
        (FIXTURES / "workflow_import_ui.json").read_text(encoding="utf-8")
    )
    source["nodes"][1]["inputs"].append({
        "name": "model",
        "type": "MODEL",
        "link": 1,
    })
    source["links"].append([1, 1, 0, 2, 0, "MODEL"])

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(source, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_UI_LINK_DUPLICATE"


def test_ui_multiple_links_to_one_target_are_rejected():
    source = json.loads(
        (FIXTURES / "workflow_import_ui.json").read_text(encoding="utf-8")
    )
    source["nodes"][1]["inputs"].append({
        "name": "model",
        "type": "MODEL",
        "link": 2,
    })
    source["links"].append([2, 1, 0, 2, 0, "MODEL"])

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(source, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_UI_LINK_DUPLICATE_TARGET"


@pytest.mark.parametrize(
    ("source", "code"),
    [
        ("not-json", "WORKFLOW_JSON_MALFORMED"),
        ([], "WORKFLOW_ROOT_INVALID"),
        ({}, "WORKFLOW_GRAPH_EMPTY"),
        ({"nodes": [], "links": "bad"}, "WORKFLOW_UI_STRUCTURE_INVALID"),
    ],
)
def test_rejects_malformed_workflow_sources(source, code):
    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(source, DEFINITIONS)
    assert exc.value.code == code


def test_missing_node_types_report_structured_diagnostics():
    graph = {
        "9": {
            "class_type": "ThirdPartyNode",
            "inputs": {"value": 1},
        }
    }

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(graph, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_NODES_MISSING"
    assert exc.value.details["diagnostics"] == [{
        "code": "NODE_TYPE_MISSING",
        "severity": "error",
        "message": "Runtime does not define node class ThirdPartyNode.",
        "node_id": "9",
    }]


def test_missing_link_target_is_rejected():
    graph = {
        "1": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["missing", 0],
                "seed": 1,
                "steps": 2,
                "cfg": 1,
                "sampler_name": "euler",
                "scheduler": "normal",
                "denoise": 1,
            },
        }
    }

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(graph, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_LINK_TARGET_MISSING"
    assert exc.value.details["source_node_id"] == "missing"


def test_invalid_source_output_slot_is_rejected():
    graph = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "x"},
        },
        "2": {
            "class_type": "KSampler",
            "inputs": {"model": ["1", 99]},
        },
    }

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(graph, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_LINK_SLOT_INVALID"


def test_negative_existing_source_slot_is_rejected_not_literal():
    graph = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "x"},
        },
        "2": {
            "class_type": "KSampler",
            "inputs": {"model": ["1", -1]},
        },
    }

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(graph, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_LINK_SLOT_INVALID"


def test_empty_ui_graph_is_rejected():
    with pytest.raises(WorkflowImportError) as exc:
        import_workflow({"nodes": [], "links": []}, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_GRAPH_EMPTY"


def test_cycle_is_rejected_instead_of_becoming_an_execution_candidate():
    definitions = {
        **DEFINITIONS,
        "ModelLoop": {
            "input": {"required": {"model": ["MODEL"]}},
            "output": ["MODEL"],
        },
    }
    graph = {
        "1": {
            "class_type": "ModelLoop",
            "inputs": {"model": ["2", 0]},
        },
        "2": {
            "class_type": "ModelLoop",
            "inputs": {"model": ["1", 0]},
        },
    }

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(graph, definitions)

    assert exc.value.code == "WORKFLOW_GRAPH_CYCLE"


def test_socket_type_mismatch_is_rejected():
    graph = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "x"},
        },
        "2": {
            "class_type": "KSampler",
            "inputs": {"model": ["1", 1]},
        },
    }

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(graph, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_SOCKET_TYPE_MISMATCH"
    assert exc.value.details["source_type"] == "CLIP"
    assert exc.value.details["target_type"] == "MODEL"


def test_ui_link_without_safe_runtime_mapping_is_explicitly_unsupported():
    source = {
        "nodes": [
            {"id": 1, "type": "CheckpointLoaderSimple", "widgets_values": ["x"]},
            {
                "id": 2,
                "type": "KSampler",
                "inputs": [],
                "widgets_values": [1, 2, 3, "euler", "normal", 1],
            },
        ],
        "links": [[1, 1, 0, 2, 9, "MODEL"]],
    }

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(source, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_UI_LINK_UNSUPPORTED"
    assert exc.value.details == {"node_id": "2", "link_id": 1}


def test_ui_extra_widget_values_are_not_guessed():
    source = {
        "nodes": [{
            "id": 1,
            "type": "CheckpointLoaderSimple",
            "widgets_values": ["x", "unexpected"],
        }],
        "links": [],
    }

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(source, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_UI_WIDGETS_UNSUPPORTED"


def test_ui_non_widget_socket_inputs_are_not_consumed_as_widgets():
    definitions = {
        **DEFINITIONS,
        "TwoSocket": {
            "input": {
                "required": {
                    "model": ["MODEL"],
                    "prompt": ["STRING"],
                }
            }
        },
    }
    source = {
        "nodes": [{
            "id": 1,
            "type": "TwoSocket",
            "inputs": [{
                "name": "model",
                "type": "MODEL",
                "link": None,
            }],
            "widgets_values": ["hello"],
        }],
        "links": [],
    }

    result = import_workflow(source, definitions)
    assert result.graph["1"]["inputs"] == {"prompt": "hello"}


def test_force_input_primitive_without_socket_metadata_is_not_a_widget():
    definitions = {
        **DEFINITIONS,
        "ForcedInput": {
            "input": {
                "required": {
                    "value": ["STRING", {"forceInput": True}],
                    "label": ["STRING"],
                }
            }
        },
    }
    source = {
        "nodes": [{
            "id": 1,
            "type": "ForcedInput",
            "inputs": [{
                "name": "value",
                "type": "STRING",
                "link": None,
            }],
            "widgets_values": ["label-value"],
        }],
        "links": [],
    }

    result = import_workflow(source, definitions)
    assert result.graph["1"]["inputs"] == {"label": "label-value"}


def test_ui_widget_value_type_mismatch_is_rejected():
    source = json.loads(
        (FIXTURES / "workflow_import_ui.json").read_text(encoding="utf-8")
    )
    source["nodes"][1]["widgets_values"][0] = "seven"

    with pytest.raises(WorkflowImportError) as exc:
        import_workflow(source, DEFINITIONS)

    assert exc.value.code == "WORKFLOW_UI_WIDGET_TYPE_INVALID"


def test_mixed_node_id_inputs_sort_without_type_error():
    graph = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "a"}},
        "other": {"class_type": "LoadImage", "inputs": {"image": "b"}},
    }

    result = import_workflow(graph, DEFINITIONS)

    assert [item.node_id for item in result.inputs] == ["1", "other"]


def test_mask_loader_advertises_runtime_writable_socket():
    graph = {
        "mask": {
            "class_type": "LoadImageMask",
            "inputs": {"image": "mask.png", "upload": "image"},
        }
    }

    result = import_workflow(graph, DEFINITIONS)

    assert result.inputs[0].kind == "mask"
    assert result.inputs[0].name == "image"


def test_required_unbound_inputs_are_diagnostics_not_execution_defaults():
    graph = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {},
        }
    }

    result = import_workflow(graph, DEFINITIONS)

    assert [item.code for item in result.diagnostics] == [
        "NODE_INPUT_UNBOUND",
        "WORKFLOW_INPUTS_NONE",
    ]
    assert result.graph == graph
    assert result.overlay_handoff["executable"] is False


def test_serialized_import_is_inert_and_policy_preserving():
    result = import_workflow(
        FIXTURES / "workflow_import_api.json",
        DEFINITIONS,
    )

    payload = result.as_dict()
    assert payload["overlay_handoff"]["enabled"] is False
    assert payload["overlay_handoff"]["install_requested"] is False
    assert payload["overlay_handoff"]["requires_server_policy"] is True
    assert "execute" not in payload


def test_realistic_overlay_candidate_is_inert_and_policy_blocked():
    fixture = json.loads(
        (FIXTURES / "workflow_import_overlay.json").read_text(encoding="utf-8")
    )
    imported = import_workflow(fixture["workflow"], DEFINITIONS)

    candidate = overlay_candidate(
        imported,
        **fixture["profile"],
    )
    payload = candidate.as_dict()

    assert payload["enabled"] is False
    assert payload["executable"] is False
    assert payload["install_requested"] is False
    assert payload["profile"]["origin"] == "overlay"
    assert payload["profile"]["enabled"] is False
    assert payload["profile"]["input"] == {
        "kind": "image",
        "node": "1",
        "input": "image",
    }
    assert "inputs" not in payload["profile"]
    assert payload["validation"]["models"]["references"] == [{
        "node_id": "2",
        "input": "ckpt_name",
        "kind": "checkpoint",
        "value": "public.safetensors",
        "resolution": "path",
        "requirement": "checkpoints/public.safetensors",
    }]
    assert payload["profile"]["requires_models"] == [
        "checkpoints/public.safetensors"
    ]
    assert payload["validation"]["graph_valid"] is True
    assert payload["validation"]["ready_for_server_validation"] is True
    assert payload["validation"]["ready_for_enable"] is False
    assert payload["validation"]["blocked"] is False
    assert payload["validation"]["requires_server_rating_policy"] is True
    assert payload["validation"]["requires_profile_validation"] is True
    assert payload["validation"]["requires_model_validation"] is True
    assert payload["validation"]["requires_explicit_enable"] is True


def test_single_input_overlay_manifest_round_trips_through_build_workflow():
    fixture = json.loads(
        (FIXTURES / "workflow_import_overlay.json").read_text(encoding="utf-8")
    )
    imported = import_workflow(fixture["workflow"], DEFINITIONS)
    candidate = overlay_candidate(imported, **fixture["profile"]).as_dict()
    profile_data = candidate["profile"]
    profile = Profile(
        id=profile_data["id"],
        name=profile_data["name"],
        description=profile_data["description"],
        kind=profile_data["kind"],
        category="Edit",
        workflow=candidate["workflow"],
        params={},
        defaults={},
        fields=[],
        input=profile_data["input"],
        requires_models=profile_data["requires_models"],
        rating=profile_data["rating"],
        origin=profile_data["origin"],
        enabled=False,
    )

    graph, _values = build_workflow(
        profile,
        "offline-job",
        "prompt",
        "",
        {},
        "replacement.png",
    )

    assert graph["1"]["inputs"]["image"] == "replacement.png"
    assert candidate["validation"]["ready_for_enable"] is False


def test_multiple_loader_overlay_is_discovery_only_and_blocked():
    graph = {
        "1": {
            "class_type": "LoadImage",
            "inputs": {"image": "one.png", "upload": "image"},
        },
        "2": {
            "class_type": "LoadImageMask",
            "inputs": {"image": "two.png", "upload": "image"},
        },
        "3": {
            "class_type": "LoadVideo",
            "inputs": {"video": "clip.mp4"},
        },
    }
    definitions = {
        **DEFINITIONS,
        "LoadVideo": {
            "input": {"required": {"video": ["STRING"]}},
        },
    }
    imported = import_workflow(graph, definitions)
    candidate = overlay_candidate(
        imported,
        profile_id="multi-input",
        name="Multiple inputs",
    ).as_dict()

    assert candidate["profile"]["input"] is None
    assert candidate["validation"]["blocked"] is True
    assert candidate["validation"]["ready_for_enable"] is False
    assert candidate["validation"]["blockers"][0]["code"] == (
        "OVERLAY_INPUT_MAPPING_UNSUPPORTED"
    )
    assert candidate["validation"]["input_mapping"]["detected_targets"] == [
        {
            "id": "1:image",
            "node_id": "1",
            "name": "image",
            "kind": "image",
            "required": True,
        },
        {
            "id": "2:image",
            "node_id": "2",
            "name": "image",
            "kind": "mask",
            "required": True,
        },
        {
            "id": "3:video",
            "node_id": "3",
            "name": "video",
            "kind": "video",
            "required": True,
        },
    ]


def test_model_dependencies_preserve_nested_paths_and_duplicate_basenames():
    graph = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "studioA/shared.safetensors"},
        },
        "2": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "studioB/shared.safetensors"},
        },
    }
    imported = import_workflow(graph, DEFINITIONS)

    candidate = overlay_candidate(
        imported,
        profile_id="nested-models",
        name="Nested models",
    ).as_dict()

    assert candidate["profile"]["requires_models"] == [
        "checkpoints/studioA/shared.safetensors",
        "checkpoints/studioB/shared.safetensors",
    ]
    assert [
        item["requirement"]
        for item in candidate["validation"]["models"]["references"]
    ] == [
        "checkpoints/studioA/shared.safetensors",
        "checkpoints/studioB/shared.safetensors",
    ]


def test_root_named_loader_subfolder_is_not_collapsed():
    graph = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "shared.safetensors"},
        },
        "2": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "checkpoints/shared.safetensors"},
        },
    }
    imported = import_workflow(graph, DEFINITIONS)
    candidate = overlay_candidate(
        imported,
        profile_id="root-named-folder",
        name="Root-named folder",
    ).as_dict()

    assert candidate["profile"]["requires_models"] == [
        "checkpoints/shared.safetensors",
        "checkpoints/checkpoints/shared.safetensors",
    ]


@pytest.mark.parametrize(
    "path",
    [
        "../shared.safetensors",
        "studio/../shared.safetensors",
        "/absolute/shared.safetensors",
        "studio\\shared.safetensors",
        "studio//shared.safetensors",
        "./shared.safetensors",
        "C:/models/shared.safetensors",
        " shared.safetensors",
        "shared.safetensors ",
        "shared.safetensors.",
    ],
)
def test_unsafe_model_paths_are_unresolved_not_requirements(path):
    graph = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": path},
        }
    }
    imported = import_workflow(graph, DEFINITIONS)
    candidate = overlay_candidate(
        imported,
        profile_id="unsafe-model",
        name="Unsafe model",
    ).as_dict()

    assert candidate["profile"]["requires_models"] == []
    assert candidate["validation"]["models"]["references"][0]["resolution"] == (
        "unresolved"
    )
    assert "requirement" not in candidate["validation"]["models"]["references"][0]


def test_clip_loader_bare_filename_remains_alias_unresolved():
    definitions = {
        **DEFINITIONS,
        "CLIPLoader": {
            "input": {
                "required": {"clip_name": ["STRING"]}
            }
        },
    }
    graph = {
        "1": {
            "class_type": "CLIPLoader",
            "inputs": {"clip_name": "qwen3vl_4b_int8_convrot.safetensors"},
        }
    }
    imported = import_workflow(graph, definitions)
    candidate = overlay_candidate(
        imported,
        profile_id="clip-alias",
        name="CLIP alias",
    ).as_dict()

    assert candidate["profile"]["requires_models"] == []
    reference = candidate["validation"]["models"]["references"][0]
    assert reference["resolution"] == "unresolved"
    assert reference["kind"] == "clip"
    assert "alias" in reference["resolution_reason"].lower()


@pytest.mark.parametrize(
    "value",
    [
        "text_encoders/qwen3vl_4b_int8_convrot.safetensors",
        "clip/qwen3vl_4b_int8_convrot.safetensors",
    ],
)
def test_explicit_clip_root_value_remains_alias_unresolved(value):
    definitions = {
        **DEFINITIONS,
        "CLIPLoader": {
            "input": {
                "required": {"clip_name": ["STRING"]}
            }
        },
    }
    graph = {
        "1": {
            "class_type": "CLIPLoader",
            "inputs": {"clip_name": value},
        }
    }
    imported = import_workflow(graph, definitions)
    candidate = overlay_candidate(
        imported,
        profile_id="clip-explicit",
        name="Explicit CLIP root",
    ).as_dict()

    assert candidate["profile"]["requires_models"] == []
    reference = candidate["validation"]["models"]["references"][0]
    assert reference["resolution"] == "unresolved"
    assert "authoritative" in reference["resolution_reason"].lower()


def test_overlay_candidate_requires_supported_profile_fields():
    imported = import_workflow(
        FIXTURES / "workflow_import_api.json",
        DEFINITIONS,
    )

    with pytest.raises(WorkflowImportError) as exc:
        overlay_candidate(imported, profile_id="", name="Bad")
    assert exc.value.code == "OVERLAY_PROFILE_INVALID"

    with pytest.raises(WorkflowImportError) as exc:
        overlay_candidate(
            imported,
            profile_id="bad-kind",
            name="Bad kind",
            kind="audio",
        )
    assert exc.value.code == "OVERLAY_PROFILE_KIND_UNSUPPORTED"
