"""Regression tests for the AI commands exposed by the GTK editor."""

import builtins
from pathlib import Path
from types import SimpleNamespace

import pytest

from apedi import plus, plus_secrets
from apedi.buffer import EditorBuffer
from apedi.settings import Settings
from apedi.window import AI_SPARKLES, EditorWindow
from apedi import plus_panel, plus_ui
from gi.repository import Gdk, Gio, Gtk


@pytest.fixture(scope="module")
def application():
    if Gdk.Display.get_default() is None:
        pytest.skip("GTK display unavailable")
    app = Gtk.Application(flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register()
    app.recent_menu = Gio.Menu()
    yield app
    app.quit()


@pytest.fixture
def window(application, monkeypatch):
    win = EditorWindow(application, Settings(language="pl", ai_translation_language="en"))
    monkeypatch.setattr(plus, "installed_version", lambda: 1)
    monkeypatch.setattr(win, "_draft_bump", lambda _tab: None)
    monkeypatch.setattr(builtins, "_", lambda text: text)
    yield win
    win.destroy()


def _add_document(window, path, text):
    buffer = EditorBuffer()
    buffer.load(text, Path(path), "utf-8", None)
    return window.add_tab(buffer, auto_preview=False, initialize_extras=False)


def _context_ai_items(model):
    items = {}
    for index in range(model.get_n_items()):
        action = model.get_item_attribute_value(index, "action", None)
        if action and action.get_string().startswith("tab-ai."):
            items[action.get_string()] = model.get_item_attribute_value(index, "label", None).get_string()
        child = model.get_item_link(index, "section")
        if child:
            items.update(_context_ai_items(child))
    return items


def _mock_provider(monkeypatch, *, explain=None, translate=None):
    worker = SimpleNamespace(explain_topic=explain, translate_markdown=translate)
    monkeypatch.setattr(plus, "load", lambda: worker)
    monkeypatch.setattr(plus_secrets, "get", lambda _provider: "test-key")
    monkeypatch.setattr(plus_ui, "background", lambda work, done: done(work(), None))


def test_explanation_stays_with_its_source_view(window, monkeypatch):
    selected = "Pierwszy akapit.\n\n" + "Drugi akapit ma więcej słów. " * 18
    first = _add_document(window, "test.md", selected)
    other = _add_document(window, "other.md", "Inne zaznaczenie")
    first.buffer.select_range(first.buffer.get_start_iter(), first.buffer.get_end_iter())
    assert window.current_tab() is other
    requests = []

    def explain(*args):
        requests.append(args)
        assert first.ai_panel.spinner.get_spinning()
        return "**Wyjaśnienie**"

    _mock_provider(monkeypatch, explain=explain)
    monkeypatch.setattr(window, "_confirm_async", lambda *a, **k: pytest.fail("Unexpected confirmation"))

    assert first.view.activate_action("tab-ai.explain", None)
    assert requests == [("openai", "test-key", selected, "pl")]
    assert window.current_tab() is other
    assert len(window.all_tabs()) == 2
    assert first.ai_panel.result == "**Wyjaśnienie**"
    assert not first.ai_panel.spinner.get_spinning()
    assert first.ai_panel.pending is None
    assert not first.ai_panel.save.get_parent().get_visible()
    first.ai_panel.copy.emit("clicked")
    assert first.ai_panel.message.get_text() == "Copied to clipboard."
    assert first.set_preview_visible(True)
    assert first.preview_visible
    first.set_preview_visible(False)
    assert not first.side_pane_visible()
    first.show_ai_panel(lambda: None)
    assert first.ai_panel.result == "**Wyjaśnienie**"
    assert first.side_pane_visible()
    assert not first.preview_visible


def test_selected_translation_replaces_original_range_and_can_be_undone(window, monkeypatch):
    prefix = "Akapit do tłumaczenia."
    full = f"{prefix}\n\nDalsza część."
    tab = _add_document(window, "translation.md", full)
    assert set(_context_ai_items(tab.view.get_extra_menu())) == {"tab-ai.translate"}
    tab.buffer.select_range(tab.buffer.get_start_iter(), tab.buffer.get_iter_at_offset(len(prefix)))
    items = _context_ai_items(tab.view.get_extra_menu())
    assert set(items) == {"tab-ai.translate", "tab-ai.explain"}
    assert all(label.startswith(AI_SPARKLES) for label in items.values())

    def translate(provider, key, text, language):
        assert (provider, text, language) == ("openai", prefix, "en")
        return SimpleNamespace(markdown="Translated.", source_language="pl")

    _mock_provider(monkeypatch, translate=translate)
    assert tab.view.activate_action("tab-ai.translate", None)
    tab.buffer.place_cursor(tab.buffer.get_end_iter())
    tab.ai_panel.replace.emit("clicked")
    assert tab.buffer.get_full_text() == "Translated.\n\nDalsza część."
    assert len(window.all_tabs()) == 1
    tab.buffer.undo()
    assert tab.buffer.get_full_text() == full


def test_edited_source_blocks_replacement_and_keeps_translation(window, monkeypatch):
    tab = _add_document(window, "translation.md", "Source text")
    tab.buffer.select_range(*tab.buffer.get_bounds())
    _mock_provider(monkeypatch, translate=lambda *_: SimpleNamespace(markdown="Result", source_language="en"))
    assert tab.view.activate_action("tab-ai.translate", None)
    tab.buffer.insert(tab.buffer.get_iter_at_offset(3), "edited ")
    panel = tab.ai_panel
    assert not panel.replace.get_sensitive()
    panel.replace.emit("clicked")
    assert panel.result == "Result"
    assert panel.copy.get_parent().get_visible()
    assert tab.buffer.get_full_text() == "Souedited rce text"


def test_full_translation_is_written_only_by_save_action(window, monkeypatch, tmp_path):
    source = tmp_path / "source.md"
    source.write_text("# Dokument")
    tab = _add_document(window, source, source.read_text())
    target = tmp_path / "source.en.md"
    _mock_provider(monkeypatch, translate=lambda *_: SimpleNamespace(markdown="# Document", source_language="pl"))

    class FileDialog:
        def __init__(self, *, title):
            pass

        def set_initial_name(self, name):
            assert name == target.name

        def set_initial_folder(self, folder):
            assert folder.get_path() == str(tmp_path)

        def save(self, parent, cancellable, callback):
            callback(self, None)

        def save_finish(self, result):
            return Gio.File.new_for_path(str(target))

    assert tab.view.activate_action("tab-ai.translate", None)
    assert not target.exists()
    assert len(window.all_tabs()) == 1
    assert not tab.ai_panel.replace.get_parent().get_visible()
    assert tab.ai_panel.save.get_parent().get_visible()
    monkeypatch.setattr(plus_panel.Gtk, "FileDialog", FileDialog)
    tab.ai_panel.save.emit("clicked")
    assert target.read_text() == "# Document"
    assert source.read_text() == "# Dokument"


def test_missing_key_and_cancel_stay_in_the_panel(window, monkeypatch):
    tab = _add_document(window, "test.md", "A topic")
    window.lookup_action("ai-explain").activate(None)
    assert tab.ai_panel.status.get_text() == "Select a topic to explain."
    tab.buffer.select_range(*tab.buffer.get_bounds())
    monkeypatch.setattr(plus, "load", lambda: object())
    monkeypatch.setattr(plus_secrets, "get", lambda _provider: "")
    work_items = []
    monkeypatch.setattr(plus_ui, "background", lambda work, done: work_items.append((work, done)))

    window.lookup_action("ai-explain").activate(None)
    work, done = work_items.pop()
    with pytest.raises(plus.PlusError) as error:
        work()
    done(None, error.value)
    assert tab.ai_panel.status.get_text() == "Add an API key for the selected provider in Apedi Plus settings."
    assert tab.ai_panel.settings.get_parent().get_visible()

    window.lookup_action("ai-explain").activate(None)
    work, done = work_items.pop()
    tab.ai_panel.cancel.emit("clicked")
    done(("Late result", None), None)
    assert tab.ai_panel.result is None
    assert tab.ai_panel.pending is None
    assert tab.ai_panel.status.get_text() == "Stopped waiting for the response."
