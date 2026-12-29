"""Who may do what. One role per person in each organisation."""
READ = {"reference.read", "ledger.read", "recon.read", "exception.read", "report.read"}
ROLES = {
    "admin": READ | {"reference.write", "user.manage", "audit.read"},          # sets the system up, but does not reconcile or approve
    "preparer": READ | {"import.run", "source.add", "recon.run", "exception.work", "decision.propose"},
    "reviewer": READ | {"exception.work", "decision.approve", "audit.read"},
    "auditor": READ | {"audit.read"},                                          # sees everything, changes nothing
}


class Refused(PermissionError):
    pass


def allowed(role, action):
    return action in ROLES.get(role, ())


def need(role, action):
    if not allowed(role, action):
        raise Refused(f"Your role ({role}) does not allow this: {action}")


def need_second_person(proposed_by, approved_by):
    """Maker-checker: nobody approves their own proposal, whatever their role."""
    if str(proposed_by) == str(approved_by):
        raise Refused("A second person must approve this")
