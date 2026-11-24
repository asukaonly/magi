"""Clear false seed_user_modified flags for shipped presets missed by v4.

Commits e86f15714 and df00b0500 updated builtin persona presets on main while
the v4_seed_ownership branch was developed in parallel. Databases that had
synced those shipped snapshots before upgrading to v4 had their untouched
builtin rows flagged with seed_user_modified = 1, blocking later preset
updates. Reset those exact shipped snapshots back to seed_user_modified = 0
while leaving genuine user edits untouched.
"""

import hashlib
import json

from alembic import op

revision = "v5"
down_revision = "v4"
branch_labels = None
depends_on = None

# Shipped builtin preset row hashes from e86f15714 and df00b0500 that were
# omitted from v4_seed_ownership._SHIPPED_SEEDS during the parallel merge.
_MISSED_SHIPPED_SEEDS = {
    # en/ember
    "634e99ddc8c4499a061eac65769d22e5ae9b4ec9ad35bfedddc01c47d9c69785",
    "21765fe23626f522784078264abf5dc54252dc2e26fd1fb6a24416f87d2f649c",
    # en/halberd
    "4333e3c4ee900926c564b5916173aded976826139b79cea1e415af23dc574227",
    "b0a486f207a6db571a7990c5152fe43b1e7508aa7df0b996c99155b1ecdc6c13",
    # en/jinx_hacker
    "336cd2c648d03683599503ea4725da9490623009c03b224a3a6b7d36d2fa662d",
    "2a7c7cfd116d1f9f14b25c47098bfa318c31f525c06909d78571f4a244789828",
    # en/nova_assistant
    "51e968824ca57556fc47de67d5b9b3f461c5c5b920a7bab6db21997b09285773",
    "4557e593eb6331dfbcb7a8359f435cef553eb06bf3badd30c3721afd6b2b2861",
    # zh/echo_ai_assistant
    "3928845fc1bb4cc6a339ad0b900f520724124fe99b8b218e40e19757a7d22e39",
    "9bfe887eb93b753f3f8b9e5d9c029ac829d6aab885f5f78f1fc75f3be3628e99",
    # zh/seven_hacker
    "cf96e5a4c9f726298086837919e2d9adfef9cada7a6bed35afce5afd07389fdf",
    # zh/sichen
    "0704458c2e84e23e47e9551d11b73a8a487e35b96ebec5b27c69d440754a4b91",
    "8d9c470e7f993fc5e1e878619846a9fd8099b32fb219d0836307e791cd550944",
    # zh/sumen_listener
    "df426a60c48881de1a37a0fcd9783067d20b2a3afa41bbfae3e6d9cee89e74ac",
    "8ff7c0bff6275358fea51ba386c24df4e109918cea6066feb943a21fac0c45d9",
}


def upgrade() -> None:
    db = op.get_bind()
    rows = db.exec_driver_sql(
        """SELECT persona_id, locale, seed_slug, slug, name, config_json, avatar_path,
                  group_name, sort_order, description
           FROM personas
           WHERE is_builtin = 1 AND seed_user_modified = 1"""
    ).fetchall()
    for persona_id, *fields in rows:
        snapshot = json.dumps(fields, ensure_ascii=False).encode("utf-8")
        if hashlib.sha256(snapshot).hexdigest() in _MISSED_SHIPPED_SEEDS:
            db.exec_driver_sql(
                "UPDATE personas SET seed_user_modified = 0 WHERE persona_id = ?",
                (persona_id,),
            )


def downgrade() -> None:
    # Clearing erroneous ownership flags is a one-way data repair.
    pass
