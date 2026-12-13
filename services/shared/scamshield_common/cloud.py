"""One small storage/queue/blob interface over two clouds.

The services only need a handful of operations, so they talk to this module
instead of a cloud SDK. CLOUD picks the backend:

  aws    DynamoDB + SQS + S3 (boto3). Locally: moto.
  azure  Table Storage + Storage Queues + Blob Storage, all in one storage
         account. In Azure each app signs in with its own managed identity
         (no keys); locally the Azurite emulator is used through a
         connection string.

Interface
  store.get(id) / put(item) / update(id, fields, unless_done) / incr(id, field, ttl)
  store.recent_checks(since, limit)   newest first
  queues.send(name, body, trace) / receive(name, max, visibility_s) / delete(name, msg)
  queues.depth(name) / dead_letter_total()
  blobs.put(key, data, content_type) / get(key)

Every backend error is raised as CloudError, so callers handle one type.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field

CLOUD = os.environ.get("CLOUD", "aws").lower()
MAX_RECEIVES = int(os.environ.get("MAX_RECEIVES", "3"))  # then the message goes to the dead-letter queue


class CloudError(Exception):
    """Any failure talking to the cloud (network, throttling, permissions)."""


class Conflict(CloudError):
    """A conditional write lost to another writer."""


@dataclass
class Message:
    body: dict
    trace: str | None
    receive_count: int
    sent_at: float
    handle: object = field(repr=False)


# =====================================================================  AWS
class _AwsStore:
    def __init__(self, table_name: str):
        from . import aws
        self._aws = aws
        self.table = aws.table(table_name)
        self.name = table_name

    def _wrap(self, fn, *a, **kw):
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            return fn(*a, **kw)
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise Conflict(str(e)) from e
            raise CloudError(str(e)) from e
        except BotoCoreError as e:
            raise CloudError(str(e)) from e

    def ping(self) -> None:
        self._wrap(self.table.meta.client.describe_table, TableName=self.name)

    def get(self, id: str) -> dict | None:
        item = self._wrap(self.table.get_item, Key={"id": id}).get("Item")
        return self._aws.from_dynamo(item) if item else None

    def put(self, item: dict) -> None:
        self._wrap(self.table.put_item, Item=self._aws.to_dynamo(item))

    def update(self, id: str, fields: dict, unless_done: bool = False) -> bool:
        kw = {}
        names = {f"#{k}": k for k in fields}
        values = {f":{k}": v for k, v in self._aws.to_dynamo(fields).items()}
        if unless_done:
            kw["ConditionExpression"] = "#status <> :done"
            names["#status"] = "status"
            values[":done"] = "done"
        try:
            self._wrap(self.table.update_item, Key={"id": id},
                       UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
                       ExpressionAttributeNames=names, ExpressionAttributeValues=values, **kw)
        except Conflict:
            return False
        return True

    def incr(self, id: str, field_name: str, ttl: int) -> int:
        resp = self._wrap(
            self.table.update_item, Key={"id": id},
            UpdateExpression="ADD #f :one SET #ttl = if_not_exists(#ttl, :ttl)",
            ExpressionAttributeNames={"#f": field_name, "#ttl": "ttl"},
            ExpressionAttributeValues={":one": 1, ":ttl": ttl},
            ReturnValues="UPDATED_NEW")
        return int(resp["Attributes"][field_name])

    def recent_checks(self, since: float = 0, limit: int = 1000) -> list[dict]:
        from boto3.dynamodb.conditions import Key
        items, start = [], None
        cond = Key("kind").eq("check") & Key("created_at").gt(int(since)) if since else Key("kind").eq("check")
        while len(items) < limit:
            kw = {"ExclusiveStartKey": start} if start else {}
            resp = self._wrap(self.table.query, IndexName="recent", ScanIndexForward=False,
                              Limit=min(250, limit), KeyConditionExpression=cond, **kw)
            items += [self._aws.from_dynamo(i) for i in resp["Items"]]
            start = resp.get("LastEvaluatedKey")
            if not start:
                break
        return items[:limit]


class _AwsQueues:
    def __init__(self):
        from . import aws
        self._aws = aws
        self.sqs = aws.client("sqs")
        self.urls = {"detonate": os.environ.get("DETONATE_QUEUE_URL", ""),
                     "verdict": os.environ.get("VERDICT_QUEUE_URL", "")}
        self.dlq_urls = [u for u in os.environ.get("DLQ_URLS", "").split(",") if u]

    def _wrap(self, fn, *a, **kw):
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            return fn(*a, **kw)
        except (BotoCoreError, ClientError) as e:
            raise CloudError(str(e)) from e

    def send(self, name: str, body: dict, trace: str | None = None) -> None:
        self._wrap(self.sqs.send_message, QueueUrl=self.urls[name], MessageBody=json.dumps(body),
                   MessageAttributes=self._aws.message_attrs(trace))

    def receive(self, name: str, max_messages: int = 1, visibility_s: int | None = None) -> list[Message]:
        # SQS redrive moves a message to the DLQ after maxReceiveCount; the
        # visibility timeout is a queue setting (infra/live/data.tf).
        raw = self._aws.receive(self.sqs, QueueUrl=self.urls[name], MaxNumberOfMessages=max_messages,
                                WaitTimeSeconds=20, MessageAttributeNames=["All"],
                                AttributeNames=["ApproximateReceiveCount", "SentTimestamp"])
        return [Message(body=json.loads(m["Body"]), trace=self._aws.trace_from(m),
                        receive_count=int(m.get("Attributes", {}).get("ApproximateReceiveCount", 1)),
                        sent_at=int(m.get("Attributes", {}).get("SentTimestamp", time.time() * 1000)) / 1000,
                        handle=m["ReceiptHandle"]) for m in raw]

    def delete(self, name: str, msg: Message) -> None:
        self._wrap(self.sqs.delete_message, QueueUrl=self.urls[name], ReceiptHandle=msg.handle)

    def _depth(self, url: str) -> dict:
        a = self._wrap(self.sqs.get_queue_attributes, QueueUrl=url,
                       AttributeNames=["ApproximateNumberOfMessages",
                                       "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
        return {"waiting": int(a.get("ApproximateNumberOfMessages", 0)),
                "in_progress": int(a.get("ApproximateNumberOfMessagesNotVisible", 0))}

    def depth(self, name: str) -> dict:
        return self._depth(self.urls[name])

    def dead_letter_total(self) -> int:
        return sum(self._depth(u)["waiting"] for u in self.dlq_urls)


class _AwsBlobs:
    def __init__(self, bucket: str):
        from . import aws
        self.s3 = aws.client("s3")
        self.bucket = bucket

    def put(self, key: str, data: bytes, content_type: str) -> None:
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)
        except (BotoCoreError, ClientError) as e:
            raise CloudError(str(e)) from e

    def get(self, key: str) -> tuple[bytes, str] | None:
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            obj = self.s3.get_object(Bucket=self.bucket, Key=key)
        except ClientError:
            return None
        except BotoCoreError as e:
            raise CloudError(str(e)) from e
        return obj["Body"].read(), obj.get("ContentType", "application/octet-stream")


# ===================================================================  Azure
# Table Storage keys may not contain '#', and every entity needs a
# PartitionKey. Checks get their own partition; other records (cache,
# in-flight, rate counters, summary) are partitioned by their id prefix.
def _keys(id: str) -> tuple[str, str]:
    if "#" in id:
        prefix, rest = id.split("#", 1)
        return prefix, rest.replace("#", "|")
    return "check", id


_JSON = "j_"  # property-name prefix for values stored as JSON text (dicts, lists)


def _to_entity(item: dict) -> dict:
    pk, rk = _keys(item["id"])
    e = {"PartitionKey": pk, "RowKey": rk}
    for k, v in item.items():
        if v is None:
            continue
        if isinstance(v, (dict, list)):
            e[_JSON + k] = json.dumps(v, default=str)
        elif isinstance(v, bool) or isinstance(v, str):
            e[k] = v
        elif isinstance(v, int):
            from azure.data.tables import EdmType, EntityProperty
            e[k] = EntityProperty(v, EdmType.INT64)
        elif isinstance(v, float):
            e[k] = v
        else:
            e[k] = str(v)
    return e


def _from_entity(e) -> dict:
    out = {}
    for k, v in dict(e).items():
        if k in ("PartitionKey", "RowKey", "Timestamp", "etag"):
            continue
        if hasattr(v, "value"):  # EntityProperty
            v = v.value
        if k.startswith(_JSON):
            out[k[len(_JSON):]] = json.loads(v)
        else:
            out[k] = v
    return out


def _azure_credential():
    from azure.identity import DefaultAzureCredential
    # AZURE_CLIENT_ID picks the app's user-assigned managed identity.
    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


def _azure_conn() -> str:
    return os.environ.get("AZURE_STORAGE_CONNECTION_STRING", "")


def _azure_account() -> str:
    return os.environ.get("AZURE_STORAGE_ACCOUNT", "")


def _azure_errors():
    from azure.core.exceptions import AzureError
    return AzureError


class _AzureStore:
    def __init__(self, table_name: str):
        from azure.data.tables import TableClient
        if _azure_conn():
            self.client = TableClient.from_connection_string(_azure_conn(), table_name=table_name)
        else:
            self.client = TableClient(endpoint=f"https://{_azure_account()}.table.core.windows.net",
                                      table_name=table_name, credential=_azure_credential())
        self.name = table_name

    def _wrap(self, fn, *a, **kw):
        from azure.core.exceptions import ResourceExistsError, ResourceModifiedError
        try:
            return fn(*a, **kw)
        except (ResourceModifiedError, ResourceExistsError) as e:
            raise Conflict(str(e)) from e
        except _azure_errors() as e:
            raise CloudError(str(e)[:500]) from e

    def _raw(self, id: str):
        from azure.core.exceptions import ResourceNotFoundError
        pk, rk = _keys(id)
        try:
            return self._wrap(self.client.get_entity, pk, rk)
        except CloudError as e:
            if isinstance(e.__cause__, ResourceNotFoundError):
                return None
            raise

    def ping(self) -> None:
        self._wrap(lambda: next(iter(self.client.query_entities("PartitionKey eq 'ping'", results_per_page=1)), None))

    def get(self, id: str) -> dict | None:
        e = self._raw(id)
        return _from_entity(e) if e is not None else None

    def put(self, item: dict) -> None:
        from azure.data.tables import UpdateMode
        self._wrap(self.client.upsert_entity, _to_entity(item), mode=UpdateMode.REPLACE)

    def update(self, id: str, fields: dict, unless_done: bool = False) -> bool:
        """Merge fields into the record. With unless_done, only while status != done.

        Table Storage has no condition expressions, so this reads the record,
        checks it, and writes back only if nobody changed it meanwhile (ETag
        match). If someone did, read again and re-check."""
        from azure.core import MatchConditions
        from azure.data.tables import UpdateMode
        for _ in range(8):
            e = self._raw(id)
            if e is None:
                if unless_done:
                    return False
                self.put({"id": id, **fields})
                return True
            if unless_done and e.get("status") == "done":
                return False
            entity = {**_to_entity({"id": id, **fields})}
            try:
                self._wrap(self.client.update_entity, entity, mode=UpdateMode.MERGE,
                           etag=e.metadata["etag"], match_condition=MatchConditions.IfNotModified)
                return True
            except Conflict:
                continue
        raise CloudError(f"too much contention updating {id}")

    def incr(self, id: str, field_name: str, ttl: int) -> int:
        from azure.core import MatchConditions
        from azure.data.tables import UpdateMode
        for _ in range(8):
            e = self._raw(id)
            try:
                if e is None:
                    self._wrap(self.client.create_entity, _to_entity({"id": id, field_name: 1, "ttl": ttl}))
                    return 1
                n = int(getattr(e.get(field_name), "value", e.get(field_name)) or 0) + 1
                self._wrap(self.client.update_entity, _to_entity({"id": id, field_name: n}), mode=UpdateMode.MERGE,
                           etag=e.metadata["etag"], match_condition=MatchConditions.IfNotModified)
                return n
            except Conflict:
                continue
        raise CloudError(f"too much contention counting {id}")

    def recent_checks(self, since: float = 0, limit: int = 1000) -> list[dict]:
        flt = "PartitionKey eq 'check'" + (f" and created_at gt {float(since)}" if since else "")
        rows = self._wrap(lambda: [_from_entity(e) for e in self.client.query_entities(flt, results_per_page=1000)])
        rows.sort(key=lambda r: float(r.get("created_at") or 0), reverse=True)
        return rows[:limit]

    def delete_older_than(self, cutoff: float) -> int:
        """Table Storage has no TTL: the scheduled job removes old checks."""
        flt = f"PartitionKey eq 'check' and created_at lt {float(cutoff)}"
        old = self._wrap(lambda: list(self.client.query_entities(flt, select=["PartitionKey", "RowKey"])))
        for e in old:
            self._wrap(self.client.delete_entity, e["PartitionKey"], e["RowKey"])
        return len(old)


class _AzureQueues:
    """Storage Queues. Dead-lettering follows the Azure convention: a message
    received more than MAX_RECEIVES times moves to '<queue>-poison'."""

    def __init__(self):
        from azure.storage.queue import QueueServiceClient
        if _azure_conn():
            self.svc = QueueServiceClient.from_connection_string(_azure_conn())
        else:
            self.svc = QueueServiceClient(f"https://{_azure_account()}.queue.core.windows.net",
                                          credential=_azure_credential())
        self.names = {"detonate": os.environ.get("DETONATE_QUEUE", "detonate"),
                      "verdict": os.environ.get("VERDICT_QUEUE", "verdict")}
        self._clients: dict = {}

    def _q(self, name: str):
        if name not in self._clients:
            self._clients[name] = self.svc.get_queue_client(name)
        return self._clients[name]

    def _wrap(self, fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except _azure_errors() as e:
            raise CloudError(str(e)[:500]) from e

    def send(self, name: str, body: dict, trace: str | None = None) -> None:
        self._wrap(self._q(self.names[name]).send_message, json.dumps({"b": body, "t": trace}))

    def receive(self, name: str, max_messages: int = 1, visibility_s: int | None = None) -> list[Message]:
        qname = self.names[name]
        q = self._q(qname)
        vis = visibility_s or int(os.environ.get("VISIBILITY_TIMEOUT_S", "120"))
        raw = self._wrap(lambda: list(q.receive_messages(messages_per_page=max_messages,
                                                         max_messages=max_messages, visibility_timeout=vis)))
        out = []
        for m in raw:
            if m.dequeue_count > MAX_RECEIVES:  # failed too often: park it for a person to look at
                self._wrap(self._q(qname + "-poison").send_message, m.content)
                self._wrap(q.delete_message, m)
                from . import obs
                obs.log("dead_lettered", level="error", queue=qname, attempts=m.dequeue_count - 1)
                obs.metric("DeadLettered", 1, Queue=qname)
                continue
            try:
                env = json.loads(m.content)
            except ValueError:
                env = {"b": {}, "t": None}
            out.append(Message(body=env.get("b") or {}, trace=env.get("t"), receive_count=m.dequeue_count,
                               sent_at=m.inserted_on.timestamp() if m.inserted_on else time.time(), handle=m))
        return out

    def delete(self, name: str, msg: Message) -> None:
        self._wrap(self._q(self.names[name]).delete_message, msg.handle)

    def depth(self, name: str) -> dict:
        n = self._wrap(lambda: self._q(self.names[name]).get_queue_properties().approximate_message_count)
        return {"waiting": int(n or 0), "in_progress": None}

    def dead_letter_total(self) -> int:
        return sum(int(self._wrap(lambda n=n: self._q(n + "-poison").get_queue_properties()
                                  .approximate_message_count) or 0)
                   for n in self.names.values())


class _AzureBlobs:
    def __init__(self, container: str):
        from azure.storage.blob import BlobServiceClient
        if _azure_conn():
            svc = BlobServiceClient.from_connection_string(_azure_conn())
        else:
            svc = BlobServiceClient(f"https://{_azure_account()}.blob.core.windows.net",
                                    credential=_azure_credential())
        self.container = svc.get_container_client(container)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        from azure.storage.blob import ContentSettings
        try:
            self.container.upload_blob(key, data, overwrite=True,
                                       content_settings=ContentSettings(content_type=content_type))
        except _azure_errors() as e:
            raise CloudError(str(e)[:500]) from e

    def get(self, key: str) -> tuple[bytes, str] | None:
        from azure.core.exceptions import ResourceNotFoundError
        try:
            d = self.container.download_blob(key)
            return d.readall(), d.properties.content_settings.content_type or "application/octet-stream"
        except ResourceNotFoundError:
            return None
        except _azure_errors() as e:
            raise CloudError(str(e)[:500]) from e


# =================================================================  factory
def store(table_name: str | None = None):
    name = table_name or os.environ["TABLE_NAME"]
    return _AzureStore(name) if CLOUD == "azure" else _AwsStore(name)


def queues():
    return _AzureQueues() if CLOUD == "azure" else _AwsQueues()


def blobs(bucket: str | None = None):
    name = bucket or os.environ["SCREENSHOT_BUCKET"]
    return _AzureBlobs(name) if CLOUD == "azure" else _AwsBlobs(name)
