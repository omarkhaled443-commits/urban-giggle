from assistant.setup import clean, fill


def test_fill_replaces_only_named_settings():
    template = "# note\nOWNER_ID=\nTIMEZONE=Africa/Cairo\n"
    assert fill(template, {"OWNER_ID": r"1\2"}) == "# note\nOWNER_ID=1\\2\nTIMEZONE=Africa/Cairo\n"


def test_clean_removes_paste_codes():
    assert clean("\x1b[200~123:AB-c_d\x1b[201~\n") == "123:AB-c_d"
    assert clean("\x1bOA\x1b[D 123:AB\u200e ") == "123:AB"
