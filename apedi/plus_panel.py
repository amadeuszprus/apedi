"""Per-tab AI response and the actions available for that response."""

from __future__ import annotations

from pathlib import Path
from threading import Event

from gi.repository import GLib, Gtk

from . import file_io


class TranslationSelection:
    def __init__(self, buffer, bounds, text: str) -> None:
        self.buffer = buffer
        self.text = text
        self.start = buffer.create_mark(None, bounds[0], False)
        self.end = buffer.create_mark(None, bounds[1], True)

    def bounds(self):
        start = self.buffer.get_iter_at_mark(self.start)
        end = self.buffer.get_iter_at_mark(self.end)
        if start.compare(end) < 0 and self.buffer.get_text(start, end, False) == self.text:
            return start, end
        return None

    def close(self) -> None:
        self.buffer.delete_mark(self.start)
        self.buffer.delete_mark(self.end)


class PlusPanel(Gtk.Box):
    def __init__(self, open_settings, editor) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, vexpand=True)
        self.open_settings = open_settings
        self.editor = editor
        self.pending: Event | None = None
        self.selection: TranslationSelection | None = None
        self.result: str | None = None
        self.save_path: Path | None = None
        self.preview = None

        intro = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5,
                        margin_top=12, margin_start=14, margin_end=14)
        self.title = Gtk.Label(label=_("AI"), xalign=0, wrap=True)
        self.title.add_css_class("title-3")
        intro.append(self.title)
        status = Gtk.Box(spacing=8)
        self.spinner = Gtk.Spinner(visible=False)
        status.append(self.spinner)
        self.status = Gtk.Label(xalign=0, wrap=True, hexpand=True)
        self.status.add_css_class("dim-label")
        status.append(self.status)
        intro.append(status)
        self.append(intro)

        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        self.append(self.body)

        self.actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=3,
                                   column_spacing=6, row_spacing=6, margin_start=10, margin_end=10,
                                   margin_bottom=10)
        self.append(self.actions)
        self.copy = self._button(_("Copy"), self._copy)
        self.replace = self._button(_("Replace Selection"), self._replace)
        self.save = self._button(_("Save Translation As…"), self._save)
        self.cancel = self._button(_("Stop Waiting"), self._cancel)
        self.settings = self._button(_("Open Apedi Plus Settings"), self._settings)
        self.message = Gtk.Label(xalign=0, wrap=True, margin_start=14, margin_end=14)
        self.append(self.message)
        self._buttons()

    def _button(self, label, callback):
        button = Gtk.Button(label=label)
        button.connect("clicked", callback)
        self.actions.append(button)
        return button

    def _buttons(self, *, settings: bool = False) -> None:
        result = self.result is not None
        self.copy.get_parent().set_visible(result)
        self.replace.get_parent().set_visible(result and self.selection is not None)
        self.save.get_parent().set_visible(result and self.save_path is not None)
        self.cancel.get_parent().set_visible(self.pending is not None)
        self.settings.get_parent().set_visible(settings)
        self.actions.set_visible(result or self.pending is not None or settings)

    def _set_status(self, message: str) -> None:
        self.status.set_text(message)
        if hasattr(self.status, "announce"):
            self.status.announce(message, Gtk.AccessibleAnnouncementPriority.MEDIUM)

    def _drop_selection(self) -> None:
        if self.selection is not None:
            self.selection.close()
            self.selection = None

    def reset(self) -> None:
        if self.pending is not None:
            self.pending.set()
            self.pending = None
        self._drop_selection()
        self.result = None
        self.save_path = None
        self.body.set_visible(False)
        self.spinner.stop()
        self.spinner.set_visible(False)
        self.message.set_text("")
        self.message.set_visible(False)
        self._buttons()

    def show_message(self, title: str, message: str, *, settings: bool = False) -> None:
        self.reset()
        self.title.set_text(title)
        self._set_status(message)
        self._buttons(settings=settings)

    def start(self, title, provider, selection, save_path) -> Event:
        self.reset()
        self.selection = selection
        self.save_path = save_path
        self.pending = Event()
        self.title.set_text(title)
        self.spinner.start()
        self.spinner.set_visible(True)
        self._set_status(_("Waiting for {provider}…").format(provider=provider))
        self._buttons()
        return self.pending

    def finish(self, text: str, source: str | None, provider: str, base: Path | None, dark: bool) -> None:
        self.pending = None
        self.spinner.stop()
        self.spinner.set_visible(False)
        status = (_("{provider} · source language: {language}").format(provider=provider, language=source)
                  if source else provider)
        self._set_status(status)
        self.result = text
        self.copy.set_label(_("Copy Markdown") if self.save_path is not None else _("Copy"))
        if self.preview is None:
            from .markdown_preview import AVAILABLE, MarkdownPreview

            if AVAILABLE:
                self.preview = MarkdownPreview()
                self.body.append(self.preview)
            else:
                view = Gtk.TextView(editable=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                    top_margin=12, left_margin=14, right_margin=14)
                scroller = Gtk.ScrolledWindow(vexpand=True)
                scroller.set_child(view)
                self.body.append(scroller)
                self.preview = view
        if isinstance(self.preview, Gtk.TextView):
            self.preview.get_buffer().set_text(text)
        else:
            self.preview.set_dark(dark)
            self.preview.update(text, base)
            self.preview.flush()
            self.preview.get_vadjustment().set_value(0)
        self.body.set_visible(True)
        self._buttons()
        self.refresh_selection()

    def set_dark(self, dark: bool) -> None:
        if self.preview is not None and hasattr(self.preview, "set_dark"):
            self.preview.set_dark(dark)

    def refresh_selection(self) -> None:
        if self.result is None or self.selection is None:
            return
        valid = self.selection.bounds() is not None
        self.replace.set_sensitive(valid)
        reason = _("The selected text changed. You can still copy the translation.") if not valid else ""
        self.message.set_text(reason)
        self.message.set_visible(not valid)

    def _cancel(self, *_args) -> None:
        self.show_message(self.title.get_text(), _("Stopped waiting for the response."))

    def _settings(self, *_args) -> None:
        self.open_settings()

    def _copy(self, *_args) -> None:
        if self.result is not None:
            self.get_clipboard().set(self.result)
            self.message.set_text(_("Copied to clipboard."))
            self.message.set_visible(True)

    def _replace(self, *_args) -> None:
        if self.result is None or self.selection is None:
            return
        bounds = self.selection.bounds()
        if bounds is None:
            self.refresh_selection()
            return
        buffer = self.selection.buffer
        self._drop_selection()
        buffer.select_range(*bounds)
        buffer.replace_selection(self.result)
        self._buttons()
        self.message.set_text(_("Selection replaced."))
        self.message.set_visible(True)
        self.editor.grab_focus()

    def _save(self, *_args) -> None:
        if self.result is None or self.save_path is None:
            return
        output = self.result
        dialog = Gtk.FileDialog(title=_("Save Translation As…"))
        dialog.set_initial_name(self.save_path.name)
        if self.save_path.is_absolute():
            from gi.repository import Gio
            dialog.set_initial_folder(Gio.File.new_for_path(str(self.save_path.parent)))

        def saved(dialog, result):
            try:
                file = dialog.save_finish(result)
            except GLib.Error as error:
                if not error.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                    self._save_error(error.message)
                return
            path = file.get_path()
            if path is None:
                self._save_error(_("Choose a local file."))
                return
            try:
                file_io.save_file(Path(path), output)
            except OSError as error:
                self._save_error(str(error))
            else:
                self.message.set_text(_("Translation saved."))
                self.message.set_visible(True)

        dialog.save(self.get_root(), None, saved)

    def _save_error(self, reason: str) -> None:
        self.message.set_text(_("Could not save translation. {reason}").format(reason=reason))
        self.message.set_visible(True)
