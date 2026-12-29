from flask import (
    Blueprint,
    abort,
    current_app,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)

from CTFd.models import Users
from CTFd.plugins import Menu
from CTFd.utils.dates import ctftime
from CTFd.utils.decorators import admins_only, authed_only, require_verified_emails
from CTFd.utils.helpers import error_for, get_errors, get_infos, info_for
from CTFd.utils.user import get_current_user, is_admin

from . import service, settings
from .models import VirtualMachine

blueprint = Blueprint("rfctf_vms", __name__, template_folder="templates")

DISTROS = [("Pentoo", 2201), ("Kali", 2202), ("Parrot", 2203), ("BlackArch", 2204)]


MY_VM = Menu(title="My VM", route="/my-vm", link_target=None)


@blueprint.before_app_request
def update_menu():
    # The queues can be set in any worker while this one is running
    others = [entry for entry in current_app.plugin_menu_bar if entry != MY_VM]
    current_app.plugin_menu_bar = others + [MY_VM] * service.configured()


@blueprint.before_request
def require_queues():
    if request.path.startswith("/my-vm") and not service.configured():
        abort(404)


def may_play():
    return ctftime() or is_admin()


def key_download(vm):
    if vm is None:
        abort(404)
    response = make_response(vm.private_key.rstrip("\n") + "\n")
    response.headers["Content-Type"] = "application/octet-stream"
    response.headers["Content-Disposition"] = "attachment; filename=RFCTF_Key"
    response.headers["Cache-Control"] = "no-store"
    return response


@blueprint.route("/my-vm")
@authed_only
@require_verified_emails
def my_vm():
    return render_template(
        "plugins/rfctf_vms/templates/my_vm.html",
        vm=service.get(get_current_user().id),
        may_play=may_play(),
        distros=DISTROS,
        infos=get_infos(),
        errors=get_errors(),
    )


@blueprint.route("/my-vm/<any(start, restart, destroy):action>", methods=["POST"])
@authed_only
@require_verified_emails
def my_vm_action(action):
    # Players may always destroy their VM, so none is left running for nothing
    if action != "destroy" and not may_play():
        abort(403, description="VMs are only available while the game is running")
    try:
        getattr(service, action)(get_current_user().id)
    except service.VmError as error:
        error_for("rfctf_vms.my_vm", str(error))
    return redirect(url_for("rfctf_vms.my_vm"))


@blueprint.route("/my-vm/key")
@authed_only
@require_verified_emails
def my_vm_key():
    if not may_play():
        abort(403, description="VMs are only available while the game is running")
    return key_download(service.get(get_current_user().id))


def admin_page(entered=None, errors=()):
    vms = VirtualMachine.query.order_by(VirtualMachine.requested_at.desc()).all()
    names = dict(
        Users.query.with_entities(Users.id, Users.name).filter(
            Users.id.in_([vm.user_id for vm in vms])
        )
    )
    return render_template(
        "plugins/rfctf_vms/templates/admin_vms.html",
        vms=vms,
        names=names,
        settings=settings.SETTINGS,
        entered=entered or {s.name: s.value for s in settings.SETTINGS},
        problems=settings.problems(),
        infos=get_infos(),
        errors=[*get_errors(), *errors],
    )


@blueprint.route("/admin/vms")
@admins_only
def admin_vms():
    return admin_page()


@blueprint.route("/admin/vms/settings", methods=["POST"])
@admins_only
def admin_settings():
    entered = {
        s.name: "\n".join(request.form.get(s.name, "").split())
        for s in settings.SETTINGS
    }
    errors = settings.save(entered, queues_locked=VirtualMachine.query.count() > 0)
    if errors:
        return admin_page(entered, [*errors, "Nothing was saved."]), 400
    info_for("rfctf_vms.admin_vms", "Settings saved.")
    return redirect(url_for("rfctf_vms.admin_vms"))


@blueprint.route("/admin/vms/start", methods=["POST"])
@admins_only
def admin_start():
    who = request.form.get("user", "").strip()
    user = Users.query.filter_by(name=who).first()
    if user is None and who.isdigit():
        user = Users.query.filter_by(id=int(who)).first()
    if user is None:
        error_for("rfctf_vms.admin_vms", f"There is no user {who!r}.")
        return redirect(url_for("rfctf_vms.admin_vms"))
    return admin_do("start", user.id, f"Starting a VM for {user.name}.")


@blueprint.route(
    "/admin/vms/<int:user_id>/<any(restart, destroy):action>", methods=["POST"]
)
@admins_only
def admin_action(user_id, action):
    done = {"restart": "Restarting the VM.", "destroy": "Destroyed the VM."}[action]
    return admin_do(action, user_id, done)


def admin_do(action, user_id, done):
    try:
        getattr(service, action)(user_id)
        info_for("rfctf_vms.admin_vms", done)
    except service.VmError as error:
        error_for("rfctf_vms.admin_vms", str(error))
    return redirect(url_for("rfctf_vms.admin_vms"))


@blueprint.route("/admin/vms/destroy-all", methods=["POST"])
@admins_only
def admin_destroy_all():
    done, failed = service.destroy_all()
    info_for("rfctf_vms.admin_vms", f"Destroyed {done} VMs.")
    if failed:
        error_for("rfctf_vms.admin_vms", f"{failed} VMs could not be destroyed.")
    return redirect(url_for("rfctf_vms.admin_vms"))


@blueprint.route("/admin/vms/<int:user_id>/key")
@admins_only
def admin_key(user_id):
    return key_download(service.get(user_id))
