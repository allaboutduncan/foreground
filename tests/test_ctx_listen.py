"""ctx.listen: a widget backend hears the events posted to another widget."""
from foreground.context import WidgetContext

AUTH = {"Authorization": "Bearer secret"}


def post(client, widget, event, data):
    return client.post(f"/api/events/{widget}", json={"event": event, "data": data}, headers=AUTH)


def registry_of(app):
    return app.extensions["foreground"].registry


def test_a_listener_hears_events_posted_to_another_widget(builtin_app, builtin_client):
    heard = []
    WidgetContext(registry_of(builtin_app), "clock").listen("now-playing", "track", heard.append)
    post(builtin_client, "now-playing", "track", {"title": "T", "artist": "A"})
    post(builtin_client, "now-playing", "audio", {"matched": True})        # another event: not heard
    post(builtin_client, "status", "track", {"title": "X", "artist": "Y"})  # another widget: not heard
    assert heard == [{"title": "T", "artist": "A"}]


def test_the_widgets_own_handlers_run_before_listeners(builtin_app, builtin_client):
    seen = []

    def listener(data):
        seen.append(builtin_client.get("/api/widgets/now-playing/now").get_json()["track"]["title"])

    WidgetContext(registry_of(builtin_app), "clock").listen("now-playing", "track", listener)
    post(builtin_client, "now-playing", "track", {"title": "T", "artist": "A"})
    assert seen == ["T"]


def test_a_listener_that_raises_stops_nothing(builtin_app, builtin_client):
    heard = []

    def broken(data):
        raise RuntimeError("boom")

    ctx = WidgetContext(registry_of(builtin_app), "clock")
    ctx.listen("now-playing", "track", broken)
    ctx.listen("now-playing", "track", heard.append)
    assert post(builtin_client, "now-playing", "track", {"title": "T", "artist": "A"}).status_code == 202
    assert len(heard) == 1
    assert builtin_client.get("/api/widgets/now-playing/now").get_json()["track"]["title"] == "T"


def test_listening_to_a_widget_that_is_not_installed_is_harmless(builtin_app, builtin_client):
    WidgetContext(registry_of(builtin_app), "clock").listen("no-such-widget", "track", lambda data: None)
    assert post(builtin_client, "now-playing", "track", {"title": "T", "artist": "A"}).status_code == 202


def test_a_failed_widget_stops_listening(builtin_app, builtin_client):
    heard = []
    registry = registry_of(builtin_app)
    WidgetContext(registry, "clock").listen("now-playing", "track", heard.append)
    registry.mark_failed("clock", "broke")
    post(builtin_client, "now-playing", "track", {"title": "T", "artist": "A"})
    assert heard == []
