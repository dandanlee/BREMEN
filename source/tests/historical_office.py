"""Fixture for pre-2.26 workflow and saved-job simulations only.

Those tests intentionally exercise combinations no longer selectable in the
product, using scripted workers. Keep the real transport guard in force. New
routing tests import office.engine.Office directly. Never bundle this fixture.
"""
from office.engine import Office as CurrentOffice


from legacy_configuration import Organization


class HistoricalOffice(CurrentOffice):
    access_store = Organization

    def route_request(self, job, profiles, scope, primary, special):
        return False

    def permits_quota_handoff(self, job, stage):
        return True


def code_call(profile, fn, *args, **kwargs):
    """Exercise the real transport with an authorized code author and a fake CLI."""
    return fn(*args,**kwargs)


def simulated_turn(session, *args, **kwargs):
    """Run a recorded event stream through the authorized transport parser."""
    session.profile={"kind":"codex"}
    return code_call(session.profile,session.run,*args,**kwargs)
