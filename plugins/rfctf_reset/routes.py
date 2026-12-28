from flask import Blueprint, redirect, render_template, url_for

from CTFd.models import Awards, Challenges, Notifications, Submissions
from CTFd.utils.decorators import admins_only
from CTFd.utils.helpers import get_infos, info_for

from . import actions

blueprint = Blueprint("rfctf_reset", __name__, template_folder="templates")


@blueprint.route("/admin/between-games")
@admins_only
def between_games():
    return render_template(
        "plugins/rfctf_reset/templates/between_games.html",
        visible=Challenges.query.filter(Challenges.state != "hidden").count(),
        submissions=Submissions.query.count(),
        awards=Awards.query.count(),
        notifications=Notifications.query.count(),
        infos=get_infos(),
    )


@blueprint.route(
    "/admin/between-games/<any('hide-challenges', 'wipe-scores', 'wipe-notifications'):action>",
    methods=["POST"],
)
@admins_only
def run(action):
    function, message = {
        "hide-challenges": (actions.hide_challenges, "Challenges hidden: {}."),
        "wipe-scores": (actions.wipe_scores, "Scores wiped. Submissions deleted: {}."),
        "wipe-notifications": (actions.wipe_notifications, "Notifications deleted: {}."),
    }[action]
    info_for("rfctf_reset.between_games", message.format(function()))
    return redirect(url_for("rfctf_reset.between_games"))
