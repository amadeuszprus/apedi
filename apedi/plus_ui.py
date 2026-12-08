"""GTK settings and background jobs for Apedi Plus."""

from __future__ import annotations

import re
from threading import Thread

from gi.repository import GLib, Gtk

from . import plus, plus_secrets


LANGUAGES = {
    "en": "English", "pl": "Polski", "de": "Deutsch", "fr": "Français",
    "es": "Español", "it": "Italiano", "pt": "Português", "nl": "Nederlands",
    "cs": "Čeština", "uk": "Українська", "ja": "日本語", "zh": "中文",
}


def user_language(settings) -> str:
    if settings.language != "auto":
        return settings.language
    for name in GLib.get_language_names():
        language = name.split(".", 1)[0].replace("_", "-")
        if re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*", language):
            return language
    return "en"


def background(work, done) -> None:
    def run() -> None:
        try:
            result = work()
        except Exception as error:
            GLib.idle_add(done, None, error)
        else:
            GLib.idle_add(done, result, None)

    Thread(target=run, daemon=True).start()


def error_message(error: Exception) -> str:
    if isinstance(error, plus.PlusError):
        return {
            "missing": _("Activate Apedi Plus to use AI."),
            "license": _("Enter an active Apedi Plus license key."),
            "download": _("The Apedi server could not deliver the module. Try again."),
            "package": _("The module signature or package is invalid."),
            "compatibility": _("This module is incompatible with your version of Apedi."),
            "storage": _("Apedi could not access the installed module."),
            "rollback": _("The server offered an older module version."),
            "provider-key": _("Add an API key for the selected provider in Apedi Plus settings."),
        }.get(str(error), _("Apedi Plus could not complete the request."))
    return {
        "key": _("The provider rejected your API key or access to the model."),
        "billing": _("The provider requires available API credit."),
        "limit": _("The provider's API limit was reached."),
        "network": _("Could not reach the AI provider."),
        "incomplete": _("The model did not return a complete answer."),
        "response": _("The model returned an unreadable answer."),
        "markdown": _("The translated text changed the Markdown structure. Try again."),
        "empty": _("There is no text to send."),
        "http": _("The provider could not process the request."),
    }.get(getattr(error, "kind", None), _("Apedi Plus could not complete the request."))


class PlusSettings(Gtk.Box):
    def __init__(self, settings, on_changed) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                         margin_top=18, margin_bottom=18, margin_start=20, margin_end=20)
        self.settings = settings
        self.on_changed = on_changed
        self.version = None
        self.busy = False

        self.status = Gtk.Label(xalign=0, wrap=True)
        self.append(self.status)

        self.license = Gtk.PasswordEntry(placeholder_text=_("Apedi Plus license key"),
                                         show_peek_icon=True, hexpand=True)
        self.license.update_property(
            [Gtk.AccessibleProperty.LABEL], [_("Apedi Plus license key")],
        )
        self.install_button = Gtk.Button(label=_("Activate and install"))
        self.install_button.connect("clicked", self._install)
        self.append(self._row(self.license, self.install_button))

        self.options = Gtk.Grid(row_spacing=10, column_spacing=14)
        self.append(self.options)
        self.provider = Gtk.ComboBoxText()
        for identifier, label, _env in plus.PROVIDERS:
            self.provider.append(identifier, label)
        if not self.provider.set_active_id(settings.ai_provider):
            self.provider.set_active(0)
        self.provider.connect("changed", self._preferences_changed)
        self._option(0, _("AI provider"), self.provider)

        self.key = Gtk.PasswordEntry(placeholder_text=_("Provider API key"),
                                     show_peek_icon=True, hexpand=True)
        self.key.update_property([Gtk.AccessibleProperty.LABEL], [_("Provider API key")])
        self.save_key = Gtk.Button(label=_("Save key"))
        self.save_key.connect("clicked", self._save_key)
        self.remove_key = Gtk.Button(label=_("Remove key"))
        self.remove_key.connect("clicked", self._remove_key)
        self._option(1, _("Provider API key"), self._row(self.key, self.save_key, self.remove_key))

        self.language = Gtk.ComboBoxText()
        self.language.append("auto", _("My language"))
        for code, name in LANGUAGES.items():
            self.language.append(code, name)
        if not self.language.set_active_id(settings.ai_translation_language):
            self.language.set_active(0)
        self.language.connect("changed", self._preferences_changed)
        self._option(2, _("Translate into"), self.language)

        note = Gtk.Label(
            label=_("AI requests send the document or selection directly to your provider. "
                    "Explanations use your interface language, or your system language when set to automatic."),
            xalign=0, wrap=True,
        )
        self.options.attach(note, 0, 3, 2, 1)
        self.message = Gtk.Label(xalign=0, wrap=True)
        self.append(self.message)
        self._refresh()

    @staticmethod
    def _row(*widgets) -> Gtk.Box:
        row = Gtk.Box(spacing=8)
        for widget in widgets:
            row.append(widget)
        return row

    def _option(self, row, name, widget) -> None:
        self.options.attach(Gtk.Label(label=name, xalign=0, mnemonic_widget=widget), 0, row, 1, 1)
        self.options.attach(widget, 1, row, 1, 1)

    def _refresh(self) -> None:
        self.version = plus.installed_version()
        self._update_controls()

    def _update_controls(self) -> None:
        active = self.version is not None
        text = (_("AI module installed · version {version}").format(version=self.version)
                if active else _("Activate Apedi Plus to install the AI module."))
        self.status.set_text(text)
        self.install_button.set_label(_("Check for updates") if active else _("Activate and install"))
        self.install_button.set_sensitive(not self.busy)
        self.license.set_sensitive(not self.busy)
        self.options.set_sensitive(active and not self.busy)

    def _preferences_changed(self, widget) -> None:
        if widget is self.provider:
            self.settings.ai_provider = self.provider.get_active_id()
            self.key.set_text("")
            self.message.set_text("")
        else:
            self.settings.ai_translation_language = self.language.get_active_id()
        self.settings.save()
        self.on_changed(self.settings)

    def _install(self, *_args) -> None:
        entered = self.license.get_text().strip()
        self.busy = True
        self._update_controls()
        self.message.set_text(_("Downloading the AI module…"))

        def work():
            license_key = entered or plus_secrets.get("license")
            version = plus.install(license_key)
            saved = plus_secrets.save("license", entered) if entered else True
            return version, saved

        def done(result, error):
            self.busy = False
            self._refresh()
            if error is not None:
                self.message.set_text(error_message(error))
                return
            self.license.set_text("")
            _version, saved = result
            self.message.set_text(
                _("The AI module is ready.") if saved
                else _("The module is ready. The license key was kept for this session only.")
            )

        background(work, done)

    def _save_key(self, *_args) -> None:
        value = self.key.get_text().strip()
        if not value or any(not 33 <= ord(char) <= 126 for char in value):
            self.message.set_text(_("Enter a valid provider API key."))
            return
        self._store_key(value)

    def _remove_key(self, *_args) -> None:
        self._store_key("")

    def _store_key(self, value: str) -> None:
        credential = self.provider.get_active_id()
        self.busy = True
        self._update_controls()

        def done(saved, error):
            self.busy = False
            self.key.set_text("")
            self._update_controls()
            if error or not saved:
                message = (_("The system keyring is unavailable. The key was kept for this session only.")
                           if value else _("Could not remove the key from the system keyring."))
            else:
                message = _("API key saved.") if value else _("API key removed.")
            self.message.set_text(message)

        background(lambda: plus_secrets.save(credential, value), done)
