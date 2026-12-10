from kai.taskspec import missing_details


def test_bare_app_request_misses_both():
    assert missing_details("Create a app") == ["platform", "purpose"]


def test_platform_only_misses_purpose():
    assert missing_details("Create an android app") == ["purpose"]


def test_platform_and_purpose_pass():
    assert missing_details("Create a todo app in Python") == []
    assert missing_details("build an android app for tracking habits") == []


def test_not_an_app_request_is_ignored():
    assert missing_details("do it") == []
    assert missing_details("summarise this PDF") == []


def test_assistant_questions_do_not_count_as_detail():
    t = "Create a app\nDetails given by the user:\n- What platform or device do you want the app for? Answer: android app"
    assert missing_details(t) == ["purpose"]
