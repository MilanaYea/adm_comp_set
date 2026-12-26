#!/usr/bin/env python3
import os, secrets
from pathlib import Path
p = Path(__file__).resolve().parent.parent / '.env'
if p.exists():
    print('.env already exists; unchanged')
else:
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write('PG_SUPERUSER_PASSWORD=' + secrets.token_hex(24) + '\n')
        f.write('PG_REPLICATION_PASSWORD=' + secrets.token_hex(24) + '\n')
    print('Created private .env (0600); values not printed')
