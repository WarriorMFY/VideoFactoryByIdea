"""任务队列 + 预算硬闸。

- 任务全部经本模块提交到 EXECUTOR（RH 并发上限 3，留余量用 2）
- spend_guard：已花 + 在途预留 + 本次预估 > 预算 → 拒绝（stop=on 拒绝一切）
"""
import threading
from concurrent.futures import ThreadPoolExecutor

STOP = False
EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tvb")

LISTENER = threading.Lock()  # 预留位：未来任务事件流用，不影响当前逻辑


def set_stop(on):
    global STOP
    STOP = bool(on)


def reserved_points(store):
    """在途任务（QUEUED/RUNNING）的预估点之和。"""
    tot = 0.0
    for j in store.job_values():
        if j.get("status") in ("QUEUED", "RUNNING"):
            tot += float((j.get("meta") or {}).get("est") or 0)
    return round(tot, 2)


def spend_guard(store, est):
    if STOP:
        raise RuntimeError("紧急停止已触发：拒绝新任务")
    reserved = reserved_points(store)
    left = float(store.ledger["budget"]) - float(store.ledger["spent"]) - reserved
    if est > left:
        raise RuntimeError(
            f"预算硬闸：可用 {left:.1f}（已花 {store.ledger['spent']:.2f} + 在途预留 {reserved:.2f}）"
            f"< 预估 {est:.1f}，拒绝提交"
        )


def job_new(store, node_id, kind, **meta):
    return store.job_new(node_id, kind, **meta)


def job_run(store, fn, j):
    def wrapper():
        try:
            fn(j)
        except Exception as e:
            j["status"] = "FAILED"
            j["error"] = str(e)[:500]
            j["progress"] = 0
            store.job_save(j)
    EXECUTOR.submit(wrapper)


def active_jobs_for(store, node_ids):
    ids = set(node_ids)
    return [j for j in store.job_values()
            if j.get("status") in ("QUEUED", "RUNNING") and j.get("nodeId") in ids]
