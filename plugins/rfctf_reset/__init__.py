from CTFd.plugins import register_admin_plugin_menu_bar

from .routes import blueprint


def load(app):
    app.register_blueprint(blueprint)
    register_admin_plugin_menu_bar("Between games", "/admin/between-games")
