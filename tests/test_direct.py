import json
import pytest

CONTRACT = 'contracts/retry_ledger.py'
SDK = 'v0.2.16'
DESCRIPTION = 'Send one order confirmation through the public test service.'
ERROR = 'The connection was lost after submission and the outcome is unknown.'
QUOTE = 'the outcome is unknown'
NOTE = 'The operator checked the service activity record.'
PROMPT = r'.*Classify a reported software operation failure.*'


def setup(direct_deploy, limit=3):
    c = direct_deploy(CONTRACT, sdk_version=SDK)
    assert c.create_operation('order-1', DESCRIPTION, limit) == '0'
    return c


def row(c, operation_id='0'):
    return json.loads(c.get_operation(operation_id))


def mock(vm, category='CHECK_STATUS', quote=QUOTE):
    vm.clear_mocks()
    vm.mock_llm(PROMPT, json.dumps({'category': category, 'error_quote': quote}))


def failure(c):
    assert c.start_attempt('0') >= 1
    assert c.report_failure('0', ERROR) == 'AWAITING_ASSESSMENT'


def test_full_check_status_and_success(direct_vm, direct_deploy):
    c = setup(direct_deploy)
    assert c.get_count() == 1
    assert c.get_operation_by_key(row(c)['owner'], 'order-1') == '0'
    failure(c)
    mock(direct_vm)
    assert c.assess_failure('0') == 'CHECK_STATUS'
    assert direct_vm.run_validator() is True
    assert row(c)['status'] == 'CHECK_STATUS'
    with direct_vm.expect_revert('not ready'):
        c.start_attempt('0')
    assert c.reconcile('0', 'NOT_EXECUTED', NOTE) == 'READY'
    assert c.start_attempt('0') == 2
    assert c.report_success('0', NOTE) == 'SUCCEEDED'
    r = row(c)
    assert r['attempt_count'] == 2
    assert r['attempts'][0]['reconciliation']['result'] == 'NOT_EXECUTED'
    assert r['attempts'][1]['outcome'] == 'SUCCESS_REPORTED'
    with direct_vm.expect_revert('not ready'):
        c.start_attempt('0')


def test_candidate_exhausts_limit(direct_vm, direct_deploy):
    c = setup(direct_deploy, 2)
    failure(c)
    mock(direct_vm, 'RETRY_CANDIDATE')
    assert c.assess_failure('0') == 'RETRY_CANDIDATE'
    assert row(c)['status'] == 'READY'
    failure(c)
    assert c.assess_failure('0') == 'RETRY_CANDIDATE'
    assert row(c)['status'] == 'EXHAUSTED'
    assert row(c)['attempt_count'] == 2
    with direct_vm.expect_revert('not ready'):
        c.start_attempt('0')


def test_reconciliation_at_limit(direct_vm, direct_deploy):
    c = setup(direct_deploy, 1)
    failure(c)
    mock(direct_vm)
    c.assess_failure('0')
    assert c.reconcile('0', 'NOT_EXECUTED', NOTE) == 'EXHAUSTED'
    assert row(c)['attempt_count'] == 1
    with direct_vm.expect_revert('not ready'):
        c.start_attempt('0')


def test_reconciliation_executed(direct_vm, direct_deploy):
    c = setup(direct_deploy, 1)
    failure(c)
    mock(direct_vm)
    c.assess_failure('0')
    assert c.reconcile('0', 'EXECUTED', NOTE) == 'SUCCEEDED'
    assert row(c)['attempts'][0]['outcome'] == 'EXECUTION_REPORTED'
    with direct_vm.expect_revert('status checking'):
        c.reconcile('0', 'NOT_EXECUTED', NOTE)


@pytest.mark.parametrize('category', ['FIX_INPUT', 'UNCLEAR'])
def test_blocking_categories(direct_vm, direct_deploy, category):
    c = setup(direct_deploy)
    failure(c)
    mock(direct_vm, category)
    assert c.assess_failure('0') == category
    assert row(c)['status'] == category
    with direct_vm.expect_revert('not ready'):
        c.start_attempt('0')
    with direct_vm.expect_revert('status checking'):
        c.reconcile('0', 'NOT_EXECUTED', NOTE)
    assert c.close_operation('0', NOTE) == 'CLOSED'
    assert row(c)['attempts'][0]['assessment']['category'] == category


def test_validator_replays_and_detects_disagreement(direct_vm, direct_deploy):
    c = setup(direct_deploy)
    failure(c)
    mock(direct_vm)
    c.assess_failure('0')
    assert direct_vm.run_validator() is True
    mock(direct_vm, 'CHECK_STATUS', 'connection was lost')
    assert direct_vm.run_validator() is True
    mock(direct_vm, 'RETRY_CANDIDATE')
    assert direct_vm.run_validator() is False
    mock(direct_vm)
    assert direct_vm.run_validator(leader_result=json.dumps({'category': 'CHECK_STATUS', 'error_quote': 'invented quote'})) is False
    assert direct_vm.run_validator(leader_result='not json') is False
    assert direct_vm.run_validator(leader_error=Exception('error')) is False


@pytest.mark.parametrize('answer', [
    [], {}, {'category': 'CHECK_STATUS'},
    {'category': 'CHECK_STATUS', 'error_quote': QUOTE, 'extra': 'x'},
    {'category': 'UNKNOWN', 'error_quote': QUOTE},
    {'category': 'CHECK_STATUS', 'error_quote': 'fabricated text'},
    {'category': 'CHECK_STATUS', 'error_quote': 'short'},
    {'category': 'CHECK_STATUS', 'error_quote': 3},
])
def test_invalid_model_output_preserves_pending(direct_vm, direct_deploy, answer):
    c = setup(direct_deploy)
    failure(c)
    direct_vm.mock_llm(PROMPT, json.dumps(answer))
    with direct_vm.expect_revert('Invalid or ungrounded'):
        c.assess_failure('0')
    assert row(c)['status'] == 'AWAITING_ASSESSMENT'
    assert row(c)['attempts'][0]['assessment'] == {}
    assert row(c)['attempt_count'] == 1


def test_owner_permissions(direct_vm, direct_deploy):
    c = setup(direct_deploy)
    from genlayer import Address
    stranger = Address('0x' + 'b' * 40)
    with direct_vm.prank(stranger):
        for fn, args in [
            (c.start_attempt, ('0',)),
            (c.report_failure, ('0', ERROR)),
            (c.assess_failure, ('0',)),
            (c.reconcile, ('0', 'NOT_EXECUTED', NOTE)),
            (c.report_success, ('0', NOTE)),
            (c.close_operation, ('0', NOTE)),
        ]:
            with direct_vm.expect_revert('Only the owner'):
                fn(*args)
        assert c.create_operation('order-1', DESCRIPTION, 1) == '1'
    assert row(c)['attempt_count'] == 0
    assert row(c, '1')['owner'] != row(c)['owner']


def test_same_owner_key_cannot_replay(direct_vm, direct_deploy):
    c = setup(direct_deploy)
    with direct_vm.expect_revert('key already used'):
        c.create_operation('order-1', DESCRIPTION, 5)
    assert c.get_count() == 1
    c.close_operation('0', NOTE)
    with direct_vm.expect_revert('key already used'):
        c.create_operation('order-1', DESCRIPTION, 5)


@pytest.mark.parametrize('limit', [0, -1, 6, 100])
def test_bad_limit(direct_vm, direct_deploy, limit):
    c = setup(direct_deploy)
    with direct_vm.expect_revert('Attempt limit'):
        c.create_operation('new-key', DESCRIPTION, limit)
    assert c.get_count() == 1


@pytest.mark.parametrize(('key', 'description'), [('', DESCRIPTION), ('x'*65, DESCRIPTION), ('new', 'too short'), ('new', 'x'*801)])
def test_invalid_create_text(direct_vm, direct_deploy, key, description):
    c = setup(direct_deploy)
    with direct_vm.expect_revert('Invalid text length'):
        c.create_operation(key, description, 2)
    assert c.get_count() == 1


def test_invalid_transitions(direct_vm, direct_deploy):
    c = setup(direct_deploy)
    for fn, args in [(c.report_failure, ('0', ERROR)), (c.assess_failure, ('0',)),
                     (c.reconcile, ('0', 'EXECUTED', NOTE)), (c.report_success, ('0', NOTE))]:
        with direct_vm.expect_revert():
            fn(*args)
    c.start_attempt('0')
    with direct_vm.expect_revert('not ready'):
        c.start_attempt('0')
    with direct_vm.expect_revert('Invalid text length'):
        c.report_failure('0', 'short')
    with direct_vm.expect_revert('Invalid text length'):
        c.report_success('0', 'short')
    assert row(c)['status'] == 'IN_FLIGHT'
    c.report_failure('0', ERROR)
    with direct_vm.expect_revert('No attempt'):
        c.report_failure('0', ERROR)
    with direct_vm.expect_revert('No attempt'):
        c.report_success('0', NOTE)


def test_reconcile_validation(direct_vm, direct_deploy):
    c = setup(direct_deploy)
    failure(c)
    mock(direct_vm)
    c.assess_failure('0')
    with direct_vm.expect_revert('Invalid reconciliation'):
        c.reconcile('0', 'UNKNOWN', NOTE)
    with direct_vm.expect_revert('Invalid text length'):
        c.reconcile('0', 'NOT_EXECUTED', 'short')
    assert row(c)['status'] == 'CHECK_STATUS'
    assert row(c)['attempts'][0]['reconciliation'] == {}


def test_close_and_unknown(direct_vm, direct_deploy):
    c = setup(direct_deploy)
    with direct_vm.expect_revert('Unknown operation'):
        c.get_operation('99')
    with direct_vm.expect_revert('Unknown operation key'):
        c.get_operation_by_key(row(c)['owner'], 'missing')
    c.start_attempt('0')
    with direct_vm.expect_revert('Invalid text length'):
        c.close_operation('0', 'short')
    assert c.close_operation('0', NOTE) == 'CLOSED'
    assert row(c)['attempts'][0]['outcome'] == 'IN_FLIGHT'
    with direct_vm.expect_revert('already closed'):
        c.close_operation('0', NOTE)
    with direct_vm.expect_revert('No attempt'):
        c.report_success('0', NOTE)


def test_two_operations_independent(direct_vm, direct_deploy):
    c = setup(direct_deploy)
    assert c.create_operation('other', DESCRIPTION, 1) == '1'
    c.start_attempt('0')
    c.start_attempt('1')
    c.report_failure('0', ERROR)
    assert c.report_success('1', NOTE) == 'SUCCEEDED'
    assert row(c)['status'] == 'AWAITING_ASSESSMENT'
    assert row(c, '1')['status'] == 'SUCCEEDED'
    assert row(c, '1')['attempt_count'] == 1
