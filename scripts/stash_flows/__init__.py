"""The interactive flows behind the stash-skill menu (standard library only).

Each flow is a callable ``flow(prompt, ctx) -> int`` registered in
:mod:`stash_flows.menu`; the menu owns the loop and the flows own one task.
"""
