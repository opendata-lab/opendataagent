"""Real MySQL transaction contracts; opt in with DATAAGENT_TEST_MYSQL=1."""
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).parents[1]))
from core.topic_task_store import TopicTaskStore

pytestmark = pytest.mark.skipif(os.environ.get("DATAAGENT_TEST_MYSQL") != "1", reason="local MySQL integration opt-in")


@pytest.fixture
def task():
    store = TopicTaskStore()
    topic = store.create_topic(title="checkpoint-test")
    task = store.create_task(topic_id=topic["topic_id"],prompt="test",provider_id="local-test",model="stub",
        timeout_seconds=1800,sql_read_timeout_seconds=300,sql_write_timeout_seconds=60)
    store.mark_task_running(task["task_id"])
    try: yield store,topic["topic_id"],task["task_id"]
    finally: store.delete_topic(topic["topic_id"])


def commit_card(store,topic_id,task_id,kind="question",version=0):
    request={"request_id":"request-1","kind":kind,"payload":{"questions":[],"tool_name":"write-record","arguments":{"x":1}}}
    record="question_request" if kind=="question" else "permission_request"
    store.commit_session_segment(task_id=task_id,expected_version=version,
        checkpoint={"header":{"type":"session","version":3},"entries":[],"leaf_id":None},
        state={"interaction":request,"usage":{"turns":1}},
        card={"record_type":record,"data":{"request_id":"request-1","questions":[],"tool_name":"write-record"}})


def test_card_and_checkpoint_are_atomic_and_a_stale_writer_is_rejected(task):
    store,topic_id,task_id=task
    with pytest.raises(KeyError):
        store.commit_session_segment(task_id=task_id,expected_version=0,
            checkpoint={"header":{},"entries":[],"leaf_id":None},state={},card={"bad":True})
    assert store.get_session_checkpoint(topic_id) is None
    assert store.get_current_question_interaction(task_id=task_id, request_id="request-1") is None
    assert store.get_task(task_id)["task_status"]=="running"
    commit_card(*task)
    assert store.get_task(task_id)["task_status"]=="waiting_input"
    restored=TopicTaskStore().get_session_checkpoint(topic_id)
    assert restored["state"]["usage"]["turns"]==1
    store.set_task_status(task_id,"running")
    with pytest.raises(ValueError,match="Stale"):
        commit_card(*task,version=0)
    assert store.get_session_checkpoint(topic_id)["version"]==1


def test_cancelled_cell_can_commit_entries_while_the_task_is_running(task):
    store, topic_id, task_id = task
    store.request_task_cancel(task_id)
    checkpoint = {"header": {"type": "session", "version": 3}, "entries": [{"id": "entry-1"}], "leaf_id": "entry-1"}
    commit = dict(task_id=task_id, expected_version=0, checkpoint=checkpoint, state={})
    with pytest.raises(ValueError, match="no longer running"):
        store.commit_session_segment(**commit)

    store.commit_session_segment(**commit, allow_cancel_requested=True)
    restored = store.get_session_checkpoint(topic_id)
    assert {key: restored[key] for key in checkpoint} == checkpoint
    assert store.get_task(task_id)["task_status"] == "running"


def test_concurrent_answers_are_recorded_once_and_requeue_the_same_task(task):
    store,topic_id,task_id=task
    commit_card(*task)
    def answer(_):
        return store.append_question_answer_if_waiting(task_id=task_id,request_id="request-1",answers=[{"selected":["A"]}])
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes=list(pool.map(answer,range(2)))
    assert sorted(outcomes)==["already_resolved","appended"]
    assert store.get_task(task_id)["task_status"]=="waiting"
    assert store.get_session_checkpoint(topic_id)["state"]["interaction"]["result"]["answers"]==[{"selected":["A"]}]
    assert store.append_question_answer_if_waiting(task_id=task_id,request_id="stale-request",answers=[])=="not_found"


def test_confirmed_operation_is_claimed_once_and_unknown_results_are_not_replayed(task):
    store,topic_id,task_id=task
    commit_card(*task,kind="permission")
    assert store.append_permission_decision_if_waiting(task_id=task_id,request_id="request-1",decision="allow")=="appended"
    claimed=store.claim_confirmed_operation(topic_id=topic_id,task_id=task_id,request_id="request-1")
    assert claimed["operation_status"]=="executing"
    with pytest.raises(ValueError,match="OPERATION_RESULT_UNKNOWN"):
        store.claim_confirmed_operation(topic_id=topic_id,task_id=task_id,request_id="request-1")
    store.save_confirmed_operation_result(topic_id=topic_id,task_id=task_id,request_id="request-1",result={"ok":True})
    cached=store.claim_confirmed_operation(topic_id=topic_id,task_id=task_id,request_id="request-1")
    assert cached["operation_status"]=="done"
    assert cached["operation_result"]=={"ok":True}


@pytest.mark.parametrize('checkpoint_state', ['missing', 'mismatched'])
def test_card_answer_conflict_rolls_back_record_and_leaves_task_parked(task, checkpoint_state):
    import json
    store, topic_id, task_id = task
    commit_card(*task)
    connection = store._connect(database=store._schema_name())
    try:
        with connection.cursor() as cursor:
            if checkpoint_state == 'missing':
                cursor.execute('DELETE FROM da_agent_session_checkpoint WHERE topic_id=%s', (topic_id,))
            else:
                state = {'interaction': {'request_id': 'newer-card', 'kind': 'question'}}
                cursor.execute('UPDATE da_agent_session_checkpoint SET state_json=%s WHERE topic_id=%s', (json.dumps(state), topic_id))
        connection.commit()
    finally:
        connection.close()
    assert store.append_question_answer_if_waiting(task_id=task_id, request_id='request-1', answers=[]) == 'status_mismatch'
    assert store.get_task(task_id)['task_status'] == 'waiting_input'
    assert store.get_current_question_interaction(task_id=task_id, request_id='request-1')['status'] != 'resolved'


def test_explicit_failed_operation_is_a_durable_reusable_result(task):
    store, topic_id, task_id = task
    commit_card(*task, kind='permission')
    store.append_permission_decision_if_waiting(task_id=task_id, request_id='request-1', decision='allow')
    store.claim_confirmed_operation(topic_id=topic_id, task_id=task_id, request_id='request-1')
    result = {'isError': True, 'content': [{'type': 'text', 'text': 'Validation rejected'}]}
    store.save_confirmed_operation_result(topic_id=topic_id, task_id=task_id, request_id='request-1', result=result)
    cached = store.claim_confirmed_operation(topic_id=topic_id, task_id=task_id, request_id='request-1')
    assert cached['operation_status'] == 'done'
    assert cached['operation_result'] == result


def test_deleting_a_topic_removes_its_event_records():
    store = TopicTaskStore()
    topic_id = store.create_topic(title="delete-records-test")["topic_id"]
    task_id = store.create_task(topic_id=topic_id,prompt="test",provider_id="local-test",model="stub",
        timeout_seconds=1800,sql_read_timeout_seconds=300,sql_write_timeout_seconds=60)["task_id"]
    store.mark_task_running(task_id)
    commit_card(store,topic_id,task_id)

    def count():
        conn = store._connect(database=store._schema_name())
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM da_agent_sdk_record WHERE topic_id = %s",(topic_id,))
                return cur.fetchone()["n"]
        finally:
            conn.close()

    assert count() > 0
    store.delete_topic(topic_id)
    assert count() == 0
