"""Regression tests for the AI commands exposed by the GTK editor."""

import builtins
from pathlib import Path
from types import SimpleNamespace

import pytest

from apedi import plus, plus_secrets
from apedi.buffer import EditorBuffer
from apedi.settings import Settings
from apedi.window import AI_SPARKLES, EditorWindow
from apedi import plus_ui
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


def test_context_explain_uses_full_selection_and_own_tab(window, monkeypatch):
    selected = "Pierwszy akapit.\n\n" + "Drugi akapit ma więcej słów. " * 18
    first = _add_document(window, "test.md", selected)
    other = _add_document(window, "other.md", "Inne zaznaczenie")
    first.buffer.select_range(first.buffer.get_start_iter(), first.buffer.get_end_iter())
    assert window.current_tab() is other
    assert window._selected_text() == ""

    requests = []
    worker = SimpleNamespace(explain_topic=lambda *args: requests.append(args) or "Wyjaśnienie")
    monkeypatch.setattr(plus, "load", lambda: worker)
    monkeypatch.setattr(plus_secrets, "get", lambda _provider: "test-key")
    monkeypatch.setattr(window, "_confirm_async", lambda _title, _detail, confirm, **_: confirm(True))

    def background(work, done):
        assert window._ai_progress.get_visible()
        assert window._ai_spinner.get_spinning()
        window._update_status()
        assert window._ai_progress.get_visible()
        done(work(), None)

    monkeypatch.setattr(plus_ui, "background", background)
    assert first.view.activate_action("tab-ai.explain", None)
    assert requests == [("openai", "test-key", selected, "pl")]
    assert window.current_tab().buffer.get_full_text() == "Wyjaśnienie"
    assert not window._ai_progress.get_visible()


def test_markdown_context_translation_and_explanation_share_sparkles(window, monkeypatch):
    prefix = "Akapit do tłumaczenia."
    tab = _add_document(window, "translation.md", f"{prefix}\n\nDalsza część.")
    items = _context_ai_items(tab.view.get_extra_menu())
    assert set(items) == {"tab-ai.translate"}
    tab.buffer.select_range(tab.buffer.get_start_iter(), tab.buffer.get_iter_at_offset(len(prefix)))
    items = _context_ai_items(tab.view.get_extra_menu())
    assert set(items) == {"tab-ai.translate", "tab-ai.explain"}
    assert all(label.startswith(AI_SPARKLES) for label in items.values())

    prompts = []
    monkeypatch.setattr(window, "_confirm_async", lambda title, detail, *_args, **_: prompts.append((title, detail)))
    assert tab.view.activate_action("tab-ai.translate", None)
    assert prompts == [("Translate with AI", "Send the selected text directly to OpenAI?")]
    tab.buffer.place_cursor(tab.buffer.get_start_iter())
    assert tab.view.activate_action("tab-ai.translate", None)
    assert prompts[-1][1] == "Send this document directly to OpenAI?"


def test_explain_shows_missing_selection_and_missing_key(window, monkeypatch):
    tab = _add_document(window, "test.md", "A topic")
    alerts = []
    monkeypatch.setattr(window, "_alert", lambda title, detail: alerts.append((title, detail)))
    window.lookup_action("ai-explain").activate(None)
    assert alerts == [("Explain Selection with AI", "Select a topic to explain.")]

    tab.buffer.select_range(tab.buffer.get_start_iter(), tab.buffer.get_end_iter())
    monkeypatch.setattr(plus, "load", lambda: object())
    monkeypatch.setattr(plus_secrets, "get", lambda _provider: "")
    prompts = []

    def prompt(title, detail, confirm, **buttons):
        prompts.append((title, detail, buttons["confirm_label"]))
        if buttons["confirm_label"] == "Explain":
            confirm(True)

    def background(work, done):
        with pytest.raises(plus.PlusError) as error:
            work()
        done(None, error.value)

    monkeypatch.setattr(window, "_confirm_async", prompt)
    monkeypatch.setattr(plus_ui, "background", background)
    window.lookup_action("ai-explain").activate(None)
    assert prompts[-1] == (
        "Explain Selection with AI",
        "Add an API key for the selected provider in Apedi Plus settings.",
        "Open Apedi Plus Settings",
    )
    assert not window._ai_progress.get_visible()
