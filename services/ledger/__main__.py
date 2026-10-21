"""Run the ledger microservice: ``python -m services.ledger`` (QUANTERM_LEDGER_HOST, QUANTERM_LEDGER_PORT; localhost:5004 by default)."""
import os

from werkzeug.serving import run_simple

from . import create_ledger_app

if __name__ == '__main__':
    run_simple(os.environ.get('QUANTERM_LEDGER_HOST', '127.0.0.1'), int(os.environ.get('QUANTERM_LEDGER_PORT', '5004')), create_ledger_app(), threaded=True)
