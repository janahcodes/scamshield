"""Creates the same table, queues and containers as infra/azure, inside the
local Azure Storage emulator (Azurite). Used only by docker-compose.azure.yml.
Safe to re-run."""
import os

from azure.core.exceptions import ResourceExistsError
from azure.data.tables import TableServiceClient
from azure.storage.blob import BlobServiceClient
from azure.storage.queue import QueueServiceClient

conn = os.environ["AZURE_STORAGE_CONNECTION_STRING"]


def ensure(fn, name):
    try:
        fn(name)
    except ResourceExistsError:
        pass


ensure(TableServiceClient.from_connection_string(conn).create_table, os.environ.get("TABLE_NAME", "checks"))
qs = QueueServiceClient.from_connection_string(conn)
for q in ("detonate", "verdict", "detonate-poison", "verdict-poison"):
    ensure(qs.create_queue, q)
bs = BlobServiceClient.from_connection_string(conn)
for c in ("screenshots", "feeds"):
    ensure(bs.create_container, c)
print("local Azure resources ready")
