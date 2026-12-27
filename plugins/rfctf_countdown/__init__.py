from CTFd.plugins import register_plugin_assets_directory, register_plugin_script


def load(app):
    register_plugin_assets_directory(app, base_path="/plugins/rfctf_countdown/assets/")
    register_plugin_script("/plugins/rfctf_countdown/assets/countdown.js")
