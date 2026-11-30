from flask import jsonify


def setup(ctx):
    def on_ping(data):
        (ctx.data_dir / "seen.txt").write_text(str(data["n"]))

    def on_boom(data):
        raise ValueError("boom handler always fails")

    ctx.on_event("ping", on_ping)
    ctx.on_event("boom", on_boom)

    @ctx.blueprint.get("/hello")
    def hello():
        return jsonify({"hello": "world"})

    @ctx.blueprint.get("/settings")
    def settings():
        return jsonify(ctx.settings())
