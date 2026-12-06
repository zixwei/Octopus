"""Artifact chunked upload with integrity verification (T14).

Chunk protocol: index starts at 0, strictly sequential; each chunk carries
sha256 (the real hex of the chunk bytes), size, lastChunk; chunk bytes are
base64 in the JSON "data" field. content-type / task_id / total size are
fixed at create time and cannot change afterwards. Terminal states
COMPLETED / TRANSFER_FAILED / VALIDATION_FAILED are reachable only from
UPLOADING, via compare-and-set.
"""
import base64
import binascii
import hashlib
import uuid

from app import storage


class ArtifactNotFound(ValueError):
    pass


class ArtifactTerminal(ValueError):
    pass


class ArtifactNotReady(ValueError):
    pass


def _public(artifact):
    return {
        "artifact_id": artifact["artifact_id"],
        "task_id": artifact["task_id"],
        "tenant_id": artifact["tenant_id"],
        "content_type": artifact["content_type"],
        "total_size": artifact["total_size"],
        "received_size": artifact["received_size"],
        "chunk_count": artifact["chunk_count"],
        "last_chunk_received": bool(artifact["last_chunk_received"]),
        "status": artifact["status"],
        "created_at": artifact["created_at"],
        "updated_at": artifact["updated_at"],
        "trace_id": artifact.get("trace_id"),
    }


def list_artifacts(task):
    return [_public(a) for a in storage.list_artifacts_for_task(task["task_id"])]


def read_artifact(task, artifact_id):
    artifact = storage.get_artifact(artifact_id)
    if artifact is None or artifact["task_id"] != task["task_id"]:
        raise ArtifactNotFound("artifact not found")
    if artifact["status"] != "COMPLETED":
        raise ArtifactNotReady("artifact is not COMPLETED (status %s)" % artifact["status"])
    chunks = storage.list_artifact_chunks(artifact_id)  # already ORDER BY chunk_index ASC
    data = b"".join(bytes(chunk["data"]) for chunk in chunks)
    if len(data) != artifact["total_size"]:
        raise ValueError("stored content size mismatch")
    return {**_public(artifact), "data": base64.b64encode(data).decode("ascii"), "sha256": hashlib.sha256(data).hexdigest()}


def create_artifact(task, content_type, total_size, trace_id=None):
    if total_size < 0:
        raise ValueError("total_size must be >= 0")
    artifact_id = str(uuid.uuid4())
    storage.insert_artifact(
        artifact_id, task["task_id"], task["tenant_id"],
        content_type, total_size, trace_id,
    )
    return _public(storage.get_artifact(artifact_id))


def _fail(artifact_id, new_status):
    storage.set_artifact_status_cas(artifact_id, "UPLOADING", new_status)


def upload_chunk(task, artifact_id, index, sha256, size, last_chunk,
                 content_type, data_b64):
    artifact = storage.get_artifact(artifact_id)
    if artifact is None or artifact["task_id"] != task["task_id"]:
        raise ArtifactNotFound("artifact not found")
    if artifact["status"] != "UPLOADING":
        raise ArtifactTerminal("artifact is already in terminal state %s" % artifact["status"])
    # Early lastChunk: any chunk after the final chunk -> VALIDATION_FAILED (N6).
    if artifact["last_chunk_received"]:
        _fail(artifact_id, "VALIDATION_FAILED")
        raise ValueError("chunk received after final chunk (early lastChunk)")
    # Strict sequence: index must equal the number of chunks already
    # received; a gap -> TRANSFER_FAILED.
    if index != artifact["chunk_count"]:
        _fail(artifact_id, "TRANSFER_FAILED")
        raise ValueError("chunk index out of sequence: expected %d, got %d"
                         % (artifact["chunk_count"], index))
    if size < 0:
        _fail(artifact_id, "VALIDATION_FAILED")
        raise ValueError("chunk size must be >= 0")
    try:
        data = base64.b64decode(data_b64, validate=True)
    except (binascii.Error, ValueError):
        _fail(artifact_id, "VALIDATION_FAILED")
        raise ValueError("data is not valid base64")
    # Integrity: declared size vs actual byte length; declared sha256 vs
    # recomputed value; chunk content-type vs the create-time binding
    # (N1/N2/N3/N4).
    if len(data) != size:
        _fail(artifact_id, "VALIDATION_FAILED")
        raise ValueError("chunk size mismatch: declared %d, actual %d"
                         % (size, len(data)))
    if hashlib.sha256(data).hexdigest() != sha256:
        _fail(artifact_id, "VALIDATION_FAILED")
        raise ValueError("chunk sha256 mismatch")
    if content_type != artifact["content_type"]:
        _fail(artifact_id, "VALIDATION_FAILED")
        raise ValueError("chunk content-type mismatch: declared %s, artifact %s"
                         % (content_type, artifact["content_type"]))
    storage.insert_artifact_chunk(
        str(uuid.uuid4()), artifact_id, task["task_id"], task["tenant_id"],
        index, sha256, size, content_type, last_chunk, data,
    )
    return _public(storage.get_artifact(artifact_id))


def complete_artifact(task, artifact_id):
    artifact = storage.get_artifact(artifact_id)
    if artifact is None or artifact["task_id"] != task["task_id"]:
        raise ArtifactNotFound("artifact not found")
    if artifact["status"] != "UPLOADING":
        raise ArtifactTerminal("artifact is already in terminal state %s" % artifact["status"])
    # Missing lastChunk: the final chunk never arrived -> refuse completion,
    # stay UPLOADING, never reach COMPLETED (doc-only gap).
    if not artifact["last_chunk_received"]:
        raise ValueError("cannot complete: final chunk (lastChunk=true) has not arrived")
    # Final integrity pass: recompute every chunk hash and size, and require
    # total received size == the total size declared at create time.
    chunks = storage.list_artifact_chunks(artifact_id)
    total = 0
    for chunk in chunks:
        data = bytes(chunk["data"])
        total += len(data)
        if len(data) != chunk["size"]:
            _fail(artifact_id, "VALIDATION_FAILED")
            raise ValueError("chunk size mismatch on completion")
        if hashlib.sha256(data).hexdigest() != chunk["sha256"]:
            _fail(artifact_id, "VALIDATION_FAILED")
            raise ValueError("chunk sha256 mismatch on completion")
        if chunk["content_type"] != artifact["content_type"]:
            _fail(artifact_id, "VALIDATION_FAILED")
            raise ValueError("chunk content-type mismatch on completion")
    if total != artifact["total_size"] or artifact["received_size"] != artifact["total_size"]:
        _fail(artifact_id, "VALIDATION_FAILED")
        raise ValueError("total received size %d != declared total size %d"
                         % (total, artifact["total_size"]))
    if not storage.set_artifact_status_cas(artifact_id, "UPLOADING", "COMPLETED"):
        raise ArtifactTerminal("artifact is already in terminal state")
    return _public(storage.get_artifact(artifact_id))
