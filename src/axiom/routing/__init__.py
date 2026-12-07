"""Order routing for Foldmark: tenant modes, an independent risk service, per-order approvals, a
transactional outbox with an immutable order ledger, broker adapters and a shadow runner.

Hard default: no live order can be dispatched. Live dispatch needs every one of a deployment
capability switch (off unless an operator sets it), a signed operator authorization, a tenant in
LIVE_APPROVE, a trade-scoped broker connection and a step-up per-order approval bound to the exact
order sheet. None of these exists in this build. The Practice ledger (`axiom.execution`) is a
separate system and still has no LIVE mode at all.
"""
