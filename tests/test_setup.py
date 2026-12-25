from assistant.setup import fill


def test_fill_replaces_only_named_settings():
    template = "# note\nOWNER_ID=\nTIMEZONE=Africa/Cairo\n"
    assert fill(template, {"OWNER_ID": r"1\2"}) == "# note\nOWNER_ID=1\\2\nTIMEZONE=Africa/Cairo\n"
