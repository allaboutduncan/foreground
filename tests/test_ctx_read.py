"""ctx.read: a widget backend reads another widget's GET routes, in process."""
from foreground.context import WidgetContext

AUTH = {"Authorization": "Bearer secret"}


def ctx_of(app, widget_id="clock"):
    return WidgetContext(app.extensions["foreground"].registry, widget_id)


def test_reads_another_widgets_json_route(builtin_app, builtin_client):
    builtin_client.post("/api/events/now-playing", json={"event": "track", "data": {"title": "T", "artist": "A"}}, headers=AUTH)
    answer = ctx_of(builtin_app).read("now-playing", "now")
    assert answer["track"]["title"] == "T"


def test_passes_the_instance_and_a_leading_slash_is_fine(builtin_app):
    assert ctx_of(builtin_app).read("now-playing", "/now", instance_id="now-playing")["track"] is None


def test_an_error_status_a_missing_route_or_a_missing_widget_is_none(builtin_app):
    ctx = ctx_of(builtin_app)
    assert ctx.read("spotify", "state", instance_id="nobody") is None   # 404
    assert ctx.read("now-playing", "no-such-route") is None
    assert ctx.read("no-such-widget", "state") is None


def test_works_off_the_request_thread(builtin_app):
    import threading

    answers = []
    thread = threading.Thread(target=lambda: answers.append(ctx_of(builtin_app).read("now-playing", "now")))
    thread.start()
    thread.join(5)
    assert answers and answers[0]["history"] == []


def test_a_route_that_raises_is_none(make_app):
    app = make_app()
    ctx = ctx_of(app, "good-backend")

    @app.get("/api/widgets/good-backend/boom")
    def boom():
        raise RuntimeError("boom")

    assert ctx.read("good-backend", "boom") is None
