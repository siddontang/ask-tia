"""Manage badges in the relay's database.
    set -a; source ~/.tia/.env; set +a
    python relay/admin.py reset sg-<uuid>     the badge lost its secret (flash erased): let it register again
    python relay/admin.py block sg-<uuid>     refuse this badge (abuse);  unblock sg-<uuid> to undo
A reset or block takes effect at the badge's next sign-in; a reset also revokes the secret it has now."""
import os, sys
from store import Store

if len(sys.argv) != 3 or sys.argv[1] not in ("reset", "block", "unblock"): sys.exit(__doc__)
cmd, device = sys.argv[1:]
s = Store(os.environ["TIA_DATABASE_URL"])
ok = s.reset(device) if cmd == "reset" else s.block(device, cmd == "block")
print(f"{cmd} {device}: {'done' if ok else 'no such badge'}"); sys.exit(0 if ok else 1)
