"""Regression tests for authoring-only Markdown containers."""

import json
from unittest.mock import MagicMock

import pytest

from confpub.applier import apply_plan
from confpub.assets import discover_assets
from confpub.config import ResolvedConfig
from confpub.converter import convert_markdown, extract_h1_title, fingerprint_content
from confpub.errors import ConfpubError, ERR_VALIDATION_MARKDOWN
from confpub.planner import create_plan
from confpub.publish import publish_page


SOURCE = """\
::: local-only
# Local title

![Local preview](preview.png)

Local-only notes.
:::

# Published title

![Published image](published.png)
"""


def test_local_only_content_title_and_fingerprint():
    storage = convert_markdown(SOURCE)
    assert storage == convert_markdown("# Published title\n\n![Published image](published.png)\n")
    assert extract_h1_title(SOURCE) == "Published title"
    changed = SOURCE.replace("Local-only notes.", "Updated draft notes.")
    assert fingerprint_content(storage) == fingerprint_content(convert_markdown(changed))


def test_local_only_does_not_change_fenced_examples():
    source = "```markdown\n::: local-only\nExample text\n:::\n```\n"
    assert "Example text" in convert_markdown(source)
    assert "::: local-only" in convert_markdown(source)


def test_nested_and_multiple_local_only_containers():
    source = ":::: panel Title\n::: local-only\nHidden one\n:::\nVisible\n::::\n\n::: local-only\nHidden two\n:::\n"
    storage = convert_markdown(source)
    assert "Hidden" not in storage
    assert "Visible" in storage
    assert 'ac:name="panel"' in storage


def test_unclosed_local_only_fails_validation():
    with pytest.raises(ConfpubError) as error:
        convert_markdown("::: local-only\nLocal notes\n")
    assert error.value.code == ERR_VALIDATION_MARKDOWN


@pytest.fixture
def local_document(tmp_path):
    (tmp_path / "page.md").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "preview.png").write_bytes(b"preview")
    (tmp_path / "published.png").write_bytes(b"published")
    return tmp_path


def test_local_only_asset_discovery_respects_explicit_manifest_assets(local_document):
    assert [a.filename for a in discover_assets(SOURCE, local_document)] == ["published.png"]
    assert {a.filename for a in discover_assets(SOURCE, local_document, ["preview.png"])} == {
        "published.png", "preview.png",
    }


def test_local_only_direct_publish_and_manifest_plan_apply(local_document, monkeypatch):
    client = MagicMock()
    client.get_page.side_effect = lambda space, title: {"id": "root"} if title == "Root" else None
    client.create_page.return_value = {"id": "123", "version": {"number": 1}}
    config = ResolvedConfig(base_url="https://example.atlassian.net/wiki")
    upload = MagicMock(return_value=[])
    for module in ("publish", "planner", "applier"):
        monkeypatch.setattr(f"confpub.{module}.load_config", lambda: config)
        monkeypatch.setattr(f"confpub.{module}.ConfluenceClient", lambda config: client)
    monkeypatch.setattr("confpub.publish.upload_assets", upload)
    monkeypatch.setattr("confpub.applier.upload_assets", upload)
    monkeypatch.setattr("confpub.config.CONFIG_DIR", local_document / "config")

    publish_page(str(local_document / "page.md"), space="DEV", parent="Root")
    storage = client.create_page.call_args.args[2]
    assert "Local" not in storage and "preview.png" not in storage
    assert [asset.filename for asset in upload.call_args.args[2]] == ["published.png"]

    # Keep the second run independent of the direct-publish lockfile.
    (local_document / "confpub.lock").unlink()
    manifest = local_document / "confpub.yaml"
    manifest.write_text(
        'schema_version: "1.0"\nspace: DEV\nparent: Root\npages:\n  - title: Published\n    file: page.md\n'
    )
    plan_file = local_document / "plan.json"
    create_plan(str(manifest), output_path=str(plan_file))
    page = json.loads(plan_file.read_text())["pages"][0]
    assert [asset["file"] for asset in page["attachments"]] == ["published.png"]

    client.create_page.reset_mock()
    upload.reset_mock()
    apply_plan(str(plan_file))
    storage = client.create_page.call_args.args[2]
    assert "Local" not in storage and "preview.png" not in storage
    assert [asset.filename for asset in upload.call_args.args[2]] == ["published.png"]
    assert (local_document / "page.md").read_text() == SOURCE
