from __future__ import annotations

import io
import json
import subprocess
import sys

import pytest

from rd_cli import cli


class StubClient:
    """Records method calls and returns canned data."""

    def __init__(self, **canned):
        self.canned = canned
        self.calls = []

    def __getattr__(self, name):
        def method(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return self.canned.get(name, {})

        return method


@pytest.fixture
def run(monkeypatch, capsys):
    """Run the CLI with a stubbed client and token, returning (exit, stdout, stub)."""

    def _run(argv, **canned):
        stub = StubClient(**canned)
        monkeypatch.setattr(cli.config, "resolve_token", lambda: "tok")
        monkeypatch.setattr(cli, "RaindropClient", lambda *a, **k: stub)
        code = cli.main(argv)
        out = capsys.readouterr()
        return code, out.out, stub

    return _run


# -- parsing ------------------------------------------------------------------


def test_no_args_prints_help_and_returns_zero(capsys):
    assert cli.main([]) == 0
    assert "usage: rd" in capsys.readouterr().out


def test_json_flag_works_after_subcommand(run):
    code, out, stub = run(["list", "--json"], get_raindrops={"items": [{"_id": 1}]})
    assert code == 0
    assert '"_id": 1' in out


def test_json_flag_works_before_subcommand(run):
    code, out, stub = run(["--json", "list"], get_raindrops={"items": [{"_id": 2}]})
    assert code == 0
    assert '"_id": 2' in out


# -- dispatch -----------------------------------------------------------------


def test_list_calls_get_raindrops(run):
    code, out, stub = run(
        ["list", "-c", "5", "-s", "python"],
        get_raindrops={"items": []},
    )
    assert code == 0
    name, args, kwargs = stub.calls[0]
    assert name == "get_raindrops"
    assert args[0] == 5
    assert kwargs["search"] == "python"


def test_list_all_uses_iterator(run):
    code, out, stub = run(["list", "--all"], iter_raindrops=[])
    assert stub.calls[0][0] == "iter_raindrops"


def test_add_passes_please_parse_by_default(run):
    code, out, stub = run(["add", "https://x.com"], create_raindrop={"_id": 9})
    name, args, kwargs = stub.calls[0]
    assert name == "create_raindrop"
    assert kwargs["please_parse"] is True


def test_add_no_parse_flag(run):
    code, out, stub = run(
        ["add", "https://x.com", "--no-parse"], create_raindrop={"_id": 9}
    )
    assert stub.calls[0][2]["please_parse"] is False


def test_edit_important_tristate(run):
    code, out, stub = run(["edit", "1", "--not-important"], update_raindrop={"_id": 1})
    assert stub.calls[0][2]["important"] is False


def test_rm_returns_nonzero_on_failure(run):
    code, out, stub = run(["rm", "1"], delete_raindrop=False)
    assert code == 1


def test_search_positional(run):
    code, out, stub = run(["search", "term"], get_raindrops={"items": []})
    assert stub.calls[0][2]["search"] == "term"


# -- grouped + aliases --------------------------------------------------------


def test_collections_tree_dispatch(run):
    code, out, stub = run(
        ["collections", "tree"], get_collections=[], get_child_collections=[]
    )
    names = [c[0] for c in stub.calls]
    assert "get_collections" in names
    assert "get_child_collections" in names


def test_backcompat_c_list_alias(run):
    code, out, stub = run(["c-list"], get_collections=[])
    assert stub.calls[0][0] == "get_collections"


def test_backcompat_t_list_alias(run):
    code, out, stub = run(["t-list"], get_tags=[])
    assert stub.calls[0][0] == "get_tags"


def test_backcompat_h_list_alias(run):
    code, out, stub = run(["h-list"], get_all_highlights=[])
    assert stub.calls[0][0] == "get_all_highlights"


def test_collections_short_alias(run):
    code, out, stub = run(["c", "list"], get_collections=[])
    assert stub.calls[0][0] == "get_collections"


# -- config (no client) -------------------------------------------------------


def test_config_set_token_needs_no_client(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    def boom():
        raise AssertionError("resolve_token should not be called")

    monkeypatch.setattr(cli.config, "resolve_token", boom)
    code = cli.main(["config", "set-token", "abc123"])
    assert code == 0
    assert "saved" in capsys.readouterr().out


def test_config_path_no_client(monkeypatch, capsys):
    monkeypatch.setattr(
        cli.config, "resolve_token", lambda: (_ for _ in ()).throw(AssertionError())
    )
    code = cli.main(["config", "path"])
    assert code == 0


# -- batch / bulk commands ----------------------------------------------------


def test_mv_id_mode_loops_single_updates(run):
    code, out, stub = run(["mv", "42", "1", "2", "3"], update_raindrop={"_id": 1})
    calls = [c for c in stub.calls if c[0] == "update_raindrop"]
    assert len(calls) == 3
    assert all(c[2]["collection_id"] == 42 for c in calls)


def test_mv_scope_mode_uses_batch(run):
    # -y because scope mode now confirms first; the count read precedes the write.
    code, out, stub = run(
        ["mv", "42", "--from", "5", "-y"],
        update_raindrops=2,
        get_raindrops={"count": 2, "items": []},
    )
    batch = [c for c in stub.calls if c[0] == "update_raindrops"][0]
    assert batch[1][0] == 5  # path scope = source
    assert batch[2]["move_to"] == 42


def test_mv_no_ids_no_scope_errors(run):
    code, out, stub = run(["mv", "42"])
    assert code == 1


def test_rm_multi_ids(run):
    code, out, stub = run(["rm", "1", "2", "3"], delete_raindrop=True)
    assert len([c for c in stub.calls if c[0] == "delete_raindrop"]) == 3


def test_rm_permanent_flag(run):
    code, out, stub = run(["rm", "1", "--permanent", "-y"], delete_raindrop=True)
    assert stub.calls[0][2]["permanent"] is True


def test_rm_scope_mode(run):
    code, out, stub = run(
        ["rm", "--from", "5", "-s", "x", "-y"],
        delete_raindrops=4,
        get_raindrops={"count": 4, "items": []},
    )
    batch = [c for c in stub.calls if c[0] == "delete_raindrops"][0]
    assert batch[1][0] == 5


# -- confirmation --------------------------------------------------------------


def test_rm_scope_aborts_without_confirmation(run):
    """A non-interactive stdin refuses rather than prompting, so nothing is written."""
    code, out, stub = run(
        ["rm", "--from", "5"],
        delete_raindrops=4,
        get_raindrops={"count": 4, "items": []},
    )
    assert code == 1
    assert not [c for c in stub.calls if c[0] == "delete_raindrops"]


def test_rm_permanent_aborts_without_confirmation(run):
    code, out, stub = run(["rm", "1", "--permanent"], delete_raindrop=True)
    assert code == 1
    assert not [c for c in stub.calls if c[0] == "delete_raindrop"]


def test_rm_to_trash_needs_no_confirmation(run):
    """Trash is recoverable, so the common case stays prompt-free."""
    code, out, stub = run(["rm", "1", "2"], delete_raindrop=True)
    assert code == 0
    assert len([c for c in stub.calls if c[0] == "delete_raindrop"]) == 2


def test_assume_yes_env_confirms(run, monkeypatch):
    monkeypatch.setenv("RD_ASSUME_YES", "1")
    code, out, stub = run(["rm", "1", "--permanent"], delete_raindrop=True)
    assert code == 0
    assert stub.calls[0][2]["permanent"] is True


def test_dry_run_skips_the_prompt(run):
    """--dry-run writes nothing, so interrogating the user first is pointless."""
    code, out, stub = run(
        ["rm", "--from", "5", "--dry-run"],
        delete_raindrops=0,
        get_raindrops={"count": 4, "items": []},
    )
    assert code == 0
    assert [c for c in stub.calls if c[0] == "delete_raindrops"]


def test_empty_trash_confirms(run):
    code, out, stub = run(["collections", "empty-trash"], empty_trash=True)
    assert code == 1
    assert not [c for c in stub.calls if c[0] == "empty_trash"]

    code, out, stub = run(["collections", "empty-trash", "-y"], empty_trash=True)
    assert code == 0
    assert [c for c in stub.calls if c[0] == "empty_trash"]


def test_tags_rm_confirms(run):
    code, out, stub = run(["tags", "rm", "junk"], delete_tags=True)
    assert code == 1
    assert not [c for c in stub.calls if c[0] == "delete_tags"]


def test_tag_scope_append_does_not_confirm(run):
    """Appending a tag is additive and reversible, so it stays unprompted."""
    code, out, stub = run(
        ["tag", "--from", "5", "--add", "x"],
        update_raindrops=3,
        get_raindrops={"count": 3, "items": []},
    )
    assert code == 0
    assert [c for c in stub.calls if c[0] == "update_raindrops"]


def test_tag_scope_clear_confirms(run):
    code, out, stub = run(
        ["tag", "--from", "5", "--clear"],
        update_raindrops=3,
        get_raindrops={"count": 3, "items": []},
    )
    assert code == 1
    assert not [c for c in stub.calls if c[0] == "update_raindrops"]


# -- open ----------------------------------------------------------------------


def test_open_launches_browser(run, monkeypatch):
    opened = []
    monkeypatch.setattr(
        "rd_cli.commands.webbrowser.open", lambda url: opened.append(url) or True
    )
    code, out, stub = run(
        ["open", "7"], get_raindrop={"_id": 7, "link": "https://example.com/a"}
    )
    assert code == 0
    assert opened == ["https://example.com/a"]


def test_open_print_does_not_launch(run, monkeypatch):
    monkeypatch.setattr(
        "rd_cli.commands.webbrowser.open",
        lambda url: (_ for _ in ()).throw(AssertionError("should not launch")),
    )
    code, out, stub = run(
        ["open", "7", "--print"],
        get_raindrop={"_id": 7, "link": "https://example.com/a"},
    )
    assert code == 0
    assert out.strip() == "https://example.com/a"


def test_open_cache_uses_permanent_copy(run, monkeypatch):
    opened = []
    monkeypatch.setattr(
        "rd_cli.commands.webbrowser.open", lambda url: opened.append(url) or True
    )
    code, out, stub = run(
        ["open", "7", "--cache"],
        get_raindrop={"_id": 7, "link": "https://example.com/a"},
        get_permanent_copy_url="https://s3.example/copy",
    )
    assert code == 0
    assert opened == ["https://s3.example/copy"]


def test_open_missing_permanent_copy_errors(run, monkeypatch):
    monkeypatch.setattr("rd_cli.commands.webbrowser.open", lambda url: True)
    code, out, stub = run(
        ["open", "7", "--cache"],
        get_raindrop={"_id": 7, "link": "https://example.com/a"},
        get_permanent_copy_url=None,
    )
    assert code == 1


def test_tag_add_id_mode_merges(run):
    code, out, stub = run(
        ["tag", "1", "--add", "new"],
        get_raindrop={"tags": ["existing"]},
        update_raindrop={},
    )
    upd = [c for c in stub.calls if c[0] == "update_raindrop"][0]
    assert set(upd[2]["tags"]) == {"existing", "new"}


def test_tag_remove_id_mode(run):
    code, out, stub = run(
        ["tag", "1", "--remove", "drop"],
        get_raindrop={"tags": ["keep", "drop"]},
        update_raindrop={},
    )
    upd = [c for c in stub.calls if c[0] == "update_raindrop"][0]
    assert upd[2]["tags"] == ["keep"]


def test_tag_scope_remove_is_rejected(run):
    code, out, stub = run(["tag", "--from", "5", "--remove", "x"])
    assert code == 1


def test_tag_nothing_to_do_errors(run):
    code, out, stub = run(["tag", "1"])
    assert code == 1


# -- ids + --from is rejected --------------------------------------------------


def test_rm_rejects_ids_combined_with_from(run):
    # The batch endpoint is scoped to the --from collection and ignores the
    # id list: `rd rm 5 --from 111` used to trash ALL of 111, not id 5.
    code, out, stub = run(["rm", "5", "--from", "111"])
    assert code == 1
    assert not [
        c for c in stub.calls if c[0] in ("delete_raindrop", "delete_raindrops")
    ]


def test_mv_rejects_ids_combined_with_from(run):
    code, out, stub = run(["mv", "42", "5", "--from", "111"])
    assert code == 1
    assert not [
        c for c in stub.calls if c[0] in ("update_raindrop", "update_raindrops")
    ]


def test_tag_rejects_ids_combined_with_from(run):
    code, out, stub = run(["tag", "5", "--from", "111", "--add", "x"])
    assert code == 1
    assert not [
        c for c in stub.calls if c[0] in ("update_raindrop", "update_raindrops")
    ]


def test_add_many_from_file(run, tmp_path):
    f = tmp_path / "urls.txt"
    f.write_text("https://a.com\nhttps://b.com\n\n")
    code, out, stub = run(["add", "--file", str(f)], create_raindrops=[{"_id": 1}])
    assert stub.calls[0][0] == "create_raindrops"
    items = stub.calls[0][1][0]
    assert [i["link"] for i in items] == ["https://a.com", "https://b.com"]
    assert all(i["pleaseParse"] == {} for i in items)  # batch parses by default


def test_add_many_honors_no_parse(run, tmp_path):
    # --no-parse was silently ignored in batch mode (items always carried
    # pleaseParse, the opposite of the flag's name); it is a batch-wide knob.
    f = tmp_path / "urls.txt"
    f.write_text("https://a.com\n")
    code, out, stub = run(
        ["add", "--file", str(f), "--no-parse"], create_raindrops=[{"_id": 1}]
    )
    assert code == 0
    assert "pleaseParse" not in stub.calls[0][1][0][0]


def test_add_many_rejects_single_add_value_flags(run, tmp_path):
    # One title (or tag set, excerpt, note, important flag) cannot sensibly
    # stamp a list of URLs: reject loudly instead of silently ignoring.
    f = tmp_path / "urls.txt"
    f.write_text("https://a.com\n")
    for flag_args in (
        ["--title", "X"],
        ["--tags", "x"],
        ["--excerpt", "e"],
        ["--note", "n"],
        ["--important"],
    ):
        code, out, stub = run(
            ["add", "--file", str(f), *flag_args], create_raindrops=[{"_id": 1}]
        )
        assert code == 1, flag_args
        assert not [c for c in stub.calls if c[0] == "create_raindrops"]


def test_collections_reorder(run):
    code, out, stub = run(
        ["collections", "reorder", "--by=-count"], reorder_collections=True
    )
    assert stub.calls[0][0] == "reorder_collections"
    assert stub.calls[0][1][0] == "-count"


def test_false_result_exits_1_in_human_mode(run):
    # The --json chokepoint unified the exit codes: a false result exits 1 in
    # human output too, matching the spec's exit-code table.
    code, out, stub = run(
        ["collections", "reorder", "--by=title"], reorder_collections=False
    )
    assert code == 1


def test_backups_create_json(run):
    code, out, stub = run(["backups", "create", "--json"], generate_backup=b"")
    assert code == 0
    assert '"requested": true' in out


def test_user_bare_shows(run):
    code, out, stub = run(["user"], get_user={"fullName": "X"})
    assert stub.calls[0][0] == "get_user"


def test_user_set_updates(run):
    code, out, stub = run(
        ["user", "set", "--name", "New Name", "--config", "lang=en"],
        update_user={},
    )
    call = stub.calls[0]
    assert call[0] == "update_user"
    assert call[2]["fullName"] == "New Name"
    assert call[2]["config"] == {"lang": "en"}


def test_dry_run_passed_to_client(monkeypatch, capsys):
    captured = {}

    class C:
        def __init__(self, *a, **k):
            captured.update(k)

        def get_user(self):
            return {}

    monkeypatch.setattr(cli.config, "resolve_token", lambda: "tok")
    monkeypatch.setattr(cli, "RaindropClient", C)
    cli.main(["--dry-run", "user"])
    assert captured.get("dry_run") is True


# -- error handling -----------------------------------------------------------


def test_missing_token_reports_clean_error(monkeypatch, capsys):
    from rd_cli.errors import ConfigError

    def boom():
        raise ConfigError("no token")

    monkeypatch.setattr(cli.config, "resolve_token", boom)
    code = cli.main(["user"])
    assert code == 1
    assert "no token" in capsys.readouterr().err


# -- sync ----------------------------------------------------------------------


@pytest.fixture
def run_sync(monkeypatch, capsys):
    """Run ``rd sync`` with stubbed clients (cmd_sync builds its own).

    Returns (exit, stdout, raindrop stub, pinboard stub)."""

    def _run(argv, rd_canned=None, pb_canned=None):
        rd = StubClient(**(rd_canned or {}))
        pb = StubClient(**(pb_canned or {}))
        monkeypatch.setattr(cli.config, "resolve_token", lambda: "rd-tok")
        monkeypatch.setattr(cli.config, "resolve_pinboard_token", lambda: "pb:tok")
        monkeypatch.setattr(cli.commands, "RaindropClient", lambda *a, **k: rd)
        monkeypatch.setattr(cli.commands, "PinboardClient", lambda *a, **k: pb)
        code = cli.main(argv)
        out = capsys.readouterr()
        return code, out.out, rd, pb

    return _run


def _one_new_raindrop():
    return {
        "iter_raindrops": [
            {
                "_id": 1,
                "link": "https://only-rd.com",
                "tags": [],
                "collection": {"$id": 0},
            }
        ],
        "get_collections": [],
        "get_child_collections": [],
    }


def test_sync_json_dry_run_emits_single_document(run_sync):
    code, out, rd, pb = run_sync(
        ["sync", "--json", "--dry-run"], rd_canned=_one_new_raindrop()
    )
    assert code == 0
    doc = json.loads(out)  # the plan lines would break this parse
    assert [f["url"] for f in doc["to_pinboard"]] == ["https://only-rd.com"]
    assert doc["to_raindrop"] == []
    assert doc["merges"] == 0


def test_sync_json_apply_emits_counts_only(run_sync):
    code, out, rd, pb = run_sync(["sync", "--json"], rd_canned=_one_new_raindrop())
    assert code == 0
    doc = json.loads(out)
    assert doc == {"added_pinboard": 1, "added_raindrop": 0, "merged": 0}
    assert "pinboard (new)" not in out  # no human plan lines before the JSON
    assert [c[0] for c in pb.calls if c[0] == "add_post"]


def test_sync_human_dry_run_prints_plan_lines(run_sync):
    code, out, rd, pb = run_sync(["sync", "--dry-run"], rd_canned=_one_new_raindrop())
    assert code == 0
    assert "raindrop -> pinboard (new): 1" in out
    assert "dry run: 1 change(s) planned, none applied" in out


def test_sync_human_apply_prints_summary(run_sync):
    code, out, rd, pb = run_sync(["sync"], rd_canned=_one_new_raindrop())
    assert code == 0
    assert "synced: +1 to pinboard, +0 to raindrop, 0 merged" in out


def test_sync_passes_dry_run_to_both_clients(monkeypatch, capsys):
    # Defense in depth: the command returns before apply_plan under --dry-run,
    # but the clients themselves are write-blocked too.
    built = {}

    class C:
        def __init__(self, *a, **k):
            built[len(built)] = k.get("dry_run")

        def __getattr__(self, name):
            if name == "iter_raindrops":
                return lambda *a, **k: []
            return lambda *a, **k: []

    monkeypatch.setattr(cli.config, "resolve_token", lambda: "rd-tok")
    monkeypatch.setattr(cli.config, "resolve_pinboard_token", lambda: "pb:tok")
    monkeypatch.setattr(cli.commands, "RaindropClient", C)
    monkeypatch.setattr(cli.commands, "PinboardClient", C)
    code = cli.main(["sync", "--dry-run"])
    capsys.readouterr()
    assert code == 0
    assert built == {0: True, 1: True}


def test_sync_merge_preserves_pinboard_date(run_sync):
    code, out, rd, pb = run_sync(
        ["sync", "--json"],
        rd_canned={
            "iter_raindrops": [
                {
                    "_id": 1,
                    "link": "https://both.com",
                    "tags": ["a"],
                    "collection": {"$id": 0},
                    "note": "",
                }
            ],
            "get_collections": [],
            "get_child_collections": [],
        },
        pb_canned={
            "get_all": [
                {
                    "href": "https://both.com",
                    "description": "B",
                    "tags": "b",
                    "extended": "",
                    "time": "2024-05-01T00:00:00Z",
                    "shared": "yes",
                    "toread": "no",
                }
            ]
        },
    )
    assert code == 0
    add = [c for c in pb.calls if c[0] == "add_post"][0]
    # The merge re-adds the bookmark; without dt it would be re-dated to now.
    assert add[2]["dt"] == "2024-05-01T00:00:00Z"


# -- help surface ---------------------------------------------------------------


def test_backcompat_aliases_hidden_from_help(capsys):
    cli.main([])
    out = capsys.readouterr().out
    assert "c-list" not in out
    assert "collections" in out


# -- the --json contract (single document on stdout, every mode) ----------------


def test_json_missing_object_exits_1(run):
    # empty_code is honored in JSON mode too: `rd view --json` on a dead id
    # exits 1 like human mode (and like `pb get`) instead of drifting to 0.
    code, out, stub = run(["view", "--json", "999"], get_raindrop={})
    assert code == 1
    assert json.loads(out) == {}


def test_json_pre_flight_error_emits_document(run):
    # Guards used to print human text to stderr and leave stdout empty in
    # JSON mode; agents parsing the run need the error as the document.
    code, out, stub = run(["rm", "--json"])
    assert code == 1
    assert "error" in json.loads(out)


def test_json_confirm_refusal_emits_document(run):
    # Non-interactive stdin refuses; the refusal is the run's single document.
    code, out, stub = run(
        ["rm", "--from", "5", "--json"],
        get_raindrops={"count": 4, "items": []},
    )
    assert code == 1
    doc = json.loads(out)
    assert "non-interactive stdin" in doc["error"]
    assert not [c for c in stub.calls if c[0] == "delete_raindrops"]


def test_export_json_requires_output(run):
    code, out, stub = run(["export", "--json"], export=b"a,b\n1,2\n")
    assert code == 1
    assert "--json" in json.loads(out)["error"]


def test_export_json_with_output_emits_metadata(run, tmp_path):
    target = tmp_path / "out.csv"
    code, out, stub = run(["export", "--json", "-o", str(target)], export=b"a,b\n1,2\n")
    assert code == 0
    doc = json.loads(out)
    assert doc["path"] == str(target)
    assert doc["bytes"] == 8
    assert doc["format"] == "csv"
    assert target.read_bytes() == b"a,b\n1,2\n"


def test_completion_json_refuses(capsys):
    code = cli.main(["completion", "--json", "bash"])
    assert code == 1
    doc = json.loads(capsys.readouterr().out)
    assert "shell script" in doc["error"]


def test_config_path_json_emits_document(monkeypatch, capsys):
    code = cli.main(["config", "path", "--json"])
    assert code == 0
    assert "path" in json.loads(capsys.readouterr().out)


def test_tag_clear_id_mode_confirms(run):
    # --clear destroys every tag with no undo; id mode now asks just like
    # scope mode (a non-interactive stdin refuses, -y pre-answers).
    code, out, stub = run(["tag", "1", "--clear"], get_raindrop={"tags": ["a"]})
    assert code == 1
    assert not [c for c in stub.calls if c[0] == "update_raindrop"]

    code, out, stub = run(["tag", "1", "--clear", "-y"], get_raindrop={"tags": ["a"]})
    assert code == 0
    assert [c for c in stub.calls if c[0] == "update_raindrop"]


def test_rm_json_payload_is_boolean_result_shape(run):
    # The spec's boolean-result shape, not the old per-id map.
    code, out, stub = run(["rm", "--json", "1", "2"], delete_raindrop=True)
    assert code == 0
    assert json.loads(out) == {"result": True}


# -- config check ---------------------------------------------------------------


def test_config_check_reports_tiers_never_values(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("RAINDROP_TOKEN", "sekrit-rd-token")
    monkeypatch.setenv("PINBOARD_TOKEN", "user:sekrit-pb")
    code = cli.main(["config", "check", "--json"])
    out = capsys.readouterr().out
    assert code == 0
    doc = json.loads(out)
    assert doc["raindrop_token"] == {"tier": "environment", "var": "RAINDROP_TOKEN"}
    assert doc["pinboard_token"] == {"tier": "environment", "var": "PINBOARD_TOKEN"}
    assert "sekrit" not in out  # the report names tiers, never values


def test_config_check_config_tier(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    cli.main(["config", "set-token", "sekrit-config-token"])
    capsys.readouterr()
    code = cli.main(["config", "check", "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert code == 0
    assert doc["raindrop_token"]["tier"] == "config.toml"
    assert doc["config_path"] == str(tmp_path / "raindrop-cli" / "config.toml")


def test_config_check_ping(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("RAINDROP_TOKEN", "sekrit")
    monkeypatch.setenv("PINBOARD_TOKEN", "user:sekrit")

    class OkClient:
        def __init__(self, token, **kwargs):
            pass

        def get_user(self):
            return {}

        def last_update(self):
            return ""

    monkeypatch.setattr(cli.commands, "RaindropClient", OkClient)
    monkeypatch.setattr(cli.commands, "PinboardClient", OkClient)
    code = cli.main(["config", "check", "--ping", "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert code == 0
    assert doc["ping"] == {"raindrop": True, "pinboard": True}


# -- highlights: collection filter + export -------------------------------------


def test_highlights_list_by_collection(run):
    code, out, stub = run(
        ["highlights", "list", "-c", "5"], get_collection_highlights=[]
    )
    assert stub.calls[0][0] == "get_collection_highlights"
    assert stub.calls[0][1][0] == 5


def test_highlights_list_rejects_raindrop_and_collection(run):
    with pytest.raises(SystemExit) as ei:
        run(["highlights", "list", "-r", "1", "-c", "5"])
    assert ei.value.code == 2  # argparse mutually exclusive group


def test_highlights_export_markdown(run, capsys):
    highlights = [
        {
            "_id": "h1",
            "text": "Orion is the new browser",
            "note": "",
            "color": "red",
            "raindropRef": 123,
            "title": "Orion Browser",
            "link": "https://apple.com",
        },
        {
            "_id": "h2",
            "text": "Second quote",
            "note": "a note",
            "color": "blue",
            "raindropRef": 123,
            "title": "Orion Browser",
            "link": "https://apple.com",
        },
    ]
    code, out, stub = run(["highlights", "export"], iter_highlights=highlights)
    assert code == 0
    md = out
    assert md.startswith("# Raindrop highlights")
    assert "## Orion Browser" in md
    assert "rd:123" in md
    assert "> Orion is the new browser" in md
    assert "*a note*" in md
    # grouped: one heading for both highlights
    assert md.count("## ") == 1


def test_highlights_export_json_and_file(run, tmp_path, capsys):
    target = tmp_path / "hl.md"
    code, out, stub = run(
        ["highlights", "export", "--json", "-o", str(target)],
        iter_highlights=[{"_id": "h1", "text": "t", "raindropRef": 7}],
    )
    assert code == 0
    doc = json.loads(out)
    assert doc["count"] == 1
    assert doc["sources"][0]["raindrop_ref"] == 7
    assert not target.exists()  # --json never writes files


# -- pinboard date filters -------------------------------------------------------


@pytest.fixture
def run_pb(monkeypatch, capsys):
    """Run a Pinboard command with a stubbed PinboardClient."""

    def _run(argv, **canned):
        stub = StubClient(**canned)
        monkeypatch.setattr(cli.config, "resolve_pinboard_token", lambda: "pb:tok")
        monkeypatch.setattr(cli, "PinboardClient", lambda *a, **k: stub)
        code = cli.main(argv)
        out = capsys.readouterr()
        return code, out.out, stub

    return _run


def test_pb_list_dates_require_all(run_pb):
    code, out, stub = run_pb(["pb", "list", "--from", "2026-01-01T00:00:00Z"])
    assert code == 1
    assert not [c for c in stub.calls if c[0] == "get_recent"]


def test_pb_list_dates_pass_through(run_pb):
    code, out, stub = run_pb(
        [
            "pb",
            "list",
            "--all",
            "--from",
            "2026-01-01T00:00:00Z",
            "--to",
            "2026-02-01T00:00:00Z",
        ],
        get_all=[],
    )
    assert code == 0
    kwargs = stub.calls[0][2]
    assert kwargs["fromdt"] == "2026-01-01T00:00:00Z"
    assert kwargs["todt"] == "2026-02-01T00:00:00Z"


# -- dupes -----------------------------------------------------------------------


def test_dupes_reports_both_services(monkeypatch, capsys):
    rd = StubClient(
        iter_raindrops=[
            {"_id": 1, "link": "https://x.com/p", "title": "First"},
            {"_id": 2, "link": "https://x.com/p/", "title": "Second"},
            {"_id": 3, "link": "https://unique.com", "title": "Only"},
        ]
    )
    pb = StubClient(get_all=[{"href": "https://a.com", "description": "A"}])
    monkeypatch.setattr(cli.config, "resolve_token", lambda: "rd-tok")
    monkeypatch.setattr(cli.config, "resolve_pinboard_token", lambda: "pb:tok")
    monkeypatch.setattr(cli.commands, "RaindropClient", lambda *a, **k: rd)
    monkeypatch.setattr(cli.commands, "PinboardClient", lambda *a, **k: pb)
    code = cli.main(["dupes", "--json"])
    out = capsys.readouterr().out
    assert code == 0
    doc = json.loads(out)
    assert len(doc["raindrop"]) == 1
    assert doc["raindrop"][0]["url"] == "https://x.com/p"
    assert [i["_id"] for i in doc["raindrop"][0]["items"]] == [1, 2]
    assert doc["pinboard"] == []


# -- bulk option validation (#1) ----------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ["rm", "12", "-s", "is:broken", "--json"],
        ["rm", "12", "-s", "", "--json"],
        ["rm", "12", "--nested", "--json"],
        ["rm", "--from", "42", "--permanent", "-y", "--json"],
        ["rm", "--from", "42", "-s", "", "-y", "--json"],
        ["rm", "--from", "42", "-s", "   ", "-y", "--json"],
        ["mv", "99", "12", "-s", "is:broken", "--json"],
        ["mv", "99", "12", "--nested", "--json"],
        ["mv", "99", "--from", "42", "-s", "", "-y", "--json"],
        ["mv", "99", "--from", "42", "-s", "   ", "-y", "--json"],
        ["tag", "--add", "foo", "--json"],
        ["tag", "12", "-s", "is:broken", "--add", "foo", "--json"],
        ["tag", "12", "--nested", "--add", "foo", "--json"],
        ["tag", "--from", "42", "-s", "", "--add", "foo", "--json"],
        ["tag", "--from", "42", "-s", "   ", "--add", "foo", "--json"],
    ],
)
def test_bulk_commands_reject_invalid_mode_options(run, argv):
    code, out, stub = run(
        argv,
        get_raindrops={"count": 2, "items": []},
        delete_raindrop=True,
        delete_raindrops=2,
        update_raindrop={"_id": 12},
        update_raindrops=2,
    )
    assert code == 1
    doc = json.loads(out)
    assert doc["error"]
    assert stub.calls == []


def test_rm_scope_filtered_and_unfiltered_controls(run):
    # Filtered scope sends the search query through to both count and delete.
    code, out, stub = run(
        ["rm", "--from", "42", "-s", "is:broken", "-y", "--json"],
        get_raindrops={"count": 2, "items": []},
        delete_raindrops=2,
    )
    assert code == 0
    assert json.loads(out) == {"modified": 2}
    count_call = [c for c in stub.calls if c[0] == "get_raindrops"][0]
    del_call = [c for c in stub.calls if c[0] == "delete_raindrops"][0]
    assert count_call[2]["search"] == "is:broken"
    assert del_call[2]["search"] == "is:broken"

    # Omitting -s remains the deliberate unfiltered collection-wide form.
    code, out, stub = run(
        ["rm", "--from", "42", "-y", "--json"],
        get_raindrops={"count": 2, "items": []},
        delete_raindrops=2,
    )
    assert code == 0
    del_call = [c for c in stub.calls if c[0] == "delete_raindrops"][0]
    assert del_call[2]["search"] == ""


def test_mv_and_tag_scope_filtered_and_unfiltered_controls(run):
    code, out, stub = run(
        ["mv", "99", "--from", "42", "-s", "is:broken", "-y", "--json"],
        get_raindrops={"count": 2, "items": []},
        update_raindrops=2,
    )
    assert code == 0
    upd = [c for c in stub.calls if c[0] == "update_raindrops"][0]
    assert upd[2]["search"] == "is:broken"

    code, out, stub = run(
        ["mv", "99", "--from", "42", "-y", "--json"],
        get_raindrops={"count": 2, "items": []},
        update_raindrops=2,
    )
    assert code == 0
    upd = [c for c in stub.calls if c[0] == "update_raindrops"][0]
    assert upd[2]["search"] == ""

    code, out, stub = run(
        ["tag", "--from", "42", "-s", "is:broken", "--add", "foo", "--json"],
        get_raindrops={"count": 2, "items": []},
        update_raindrops=2,
    )
    assert code == 0
    upd = [c for c in stub.calls if c[0] == "update_raindrops"][0]
    assert upd[2]["search"] == "is:broken"

    code, out, stub = run(
        ["tag", "--from", "42", "--add", "foo", "--json"],
        get_raindrops={"count": 2, "items": []},
        update_raindrops=2,
    )
    assert code == 0
    upd = [c for c in stub.calls if c[0] == "update_raindrops"][0]
    assert upd[2]["search"] == ""


# -- batch add UTF-8 decode handling (#2) -------------------------------------


def test_add_many_invalid_utf8_file_json_and_human(monkeypatch, tmp_path, capsys):
    bad = tmp_path / "urls.txt"
    bad.write_bytes(b"https://a.com\nhttps://example.test/\xff\n")

    stub = StubClient(create_raindrops=[{"_id": 1}])
    monkeypatch.setattr(cli.config, "resolve_token", lambda: "tok")
    monkeypatch.setattr(cli, "RaindropClient", lambda *a, **k: stub)

    code = cli.main(["--json", "add", "--file", str(bad)])
    captured = capsys.readouterr()
    assert code == 1
    doc = json.loads(captured.out)
    assert str(bad) in doc["error"]
    assert "UTF-8" in doc["error"]
    assert "Traceback" not in captured.err
    assert stub.calls == []

    code = cli.main(["add", "--file", str(bad)])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert str(bad) in captured.err
    assert "UTF-8" in captured.err
    assert "Traceback" not in captured.err
    assert stub.calls == []


def test_add_many_valid_utf8_file_control(run, tmp_path):
    good = tmp_path / "urls.txt"
    good.write_text("https://a.com\nhttps://example.test/café\n", encoding="utf-8")
    code, out, stub = run(
        ["--json", "add", "--file", str(good)],
        create_raindrops=[{"_id": 1}, {"_id": 2}],
    )
    assert code == 0
    assert [i["link"] for i in stub.calls[0][1][0]] == [
        "https://a.com",
        "https://example.test/café",
    ]


def test_add_many_invalid_utf8_stdin_json_and_human(monkeypatch, capsys):
    stub = StubClient(create_raindrops=[{"_id": 1}])
    monkeypatch.setattr(cli.config, "resolve_token", lambda: "tok")
    monkeypatch.setattr(cli, "RaindropClient", lambda *a, **k: stub)

    monkeypatch.setattr(
        cli.commands.sys,
        "stdin",
        io.TextIOWrapper(
            io.BytesIO(b"https://a.com\nhttps://example.test/\xff\n"),
            encoding="utf-8",
            errors="strict",
        ),
    )
    code = cli.main(["--json", "add", "--stdin"])
    captured = capsys.readouterr()
    assert code == 1
    doc = json.loads(captured.out)
    assert "stdin" in doc["error"]
    assert "UTF-8" in doc["error"]
    assert "Traceback" not in captured.err
    assert stub.calls == []

    monkeypatch.setattr(
        cli.commands.sys,
        "stdin",
        io.TextIOWrapper(
            io.BytesIO(b"https://a.com\nhttps://example.test/\xff\n"),
            encoding="utf-8",
            errors="strict",
        ),
    )
    code = cli.main(["add", "--stdin"])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "stdin" in captured.err
    assert "UTF-8" in captured.err
    assert "Traceback" not in captured.err
    assert stub.calls == []


def test_add_many_rejects_invalid_utf8_from_a_pipe(monkeypatch):
    monkeypatch.setenv("RAINDROP_TOKEN", "test-token")
    monkeypatch.setenv("PYTHONUTF8", "1")
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    result = subprocess.run(
        [sys.executable, "-B", "-m", "rd_cli", "--json", "--dry-run", "add", "--stdin"],
        input=b"https://a.com\nhttps://example.test/\xff\n",
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1
    error = json.loads(result.stdout)["error"]
    assert "stdin" in error
    assert "UTF-8" in error
    assert result.stderr == b""
