"""
Regression tests for WorkflowState optimistic concurrency control in
build_orchestrator_agent().

Verifies all four routing tools:
  - route_to_inventory_agent
  - route_to_policy_agent
  - route_to_refund_agent
  - route_to_communication_agent
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import agent_orchestrator as ao


class TestWorkflowStateOptimisticLocking(unittest.TestCase):
    """Verify pre-invocation version capture and strict optimistic locking."""

    def _build_orchestrator_with_mock_workers(self):
        inv = MagicMock(return_value="inventory facts")
        ref = MagicMock(return_value="refund decision")
        pol = MagicMock(return_value="policy summary")
        com = MagicMock(return_value="final customer reply")
        orch = ao.build_orchestrator_agent(inv, ref, pol, com)
        tools = orch.tool_registry.registry
        workers = {
            'route_to_inventory_agent': inv,
            'route_to_policy_agent': pol,
            'route_to_refund_agent': ref,
            'route_to_communication_agent': com,
        }
        return tools, workers

    def test_all_four_routing_tools_use_pre_invocation_version(self):
        """
        Even if WorkflowState advances concurrently while a worker runs,
        _update_workflow_state must be called with the pre-invocation version,
        never a newly fetched post-worker version.
        """
        tool_cases = [
            ('route_to_inventory_agent', ('sess-1', 'CUST-001', 'check order'), 0, 'inventory_agent'),
            ('route_to_policy_agent', ('sess-2', 'return policy?'), 1, 'policy_agent'),
            ('route_to_refund_agent', ('sess-3', 'CUST-001', 'refund please'), 2, 'refund_agent'),
            ('route_to_communication_agent', ('sess-4', 'CUST-001', 'reply'), 3, 'communication_agent'),
        ]

        for tool_name, args, initial_version, column in tool_cases:
            with self.subTest(tool=tool_name):
                tools, workers = self._build_orchestrator_with_mock_workers()
                call_order = []

                def fake_read(session_id):
                    call_order.append('read')
                    # First read returns initial_version; any subsequent read would return a newer version
                    if call_order.count('read') == 1:
                        return {
                            'session_id': session_id,
                            'customer_id': 'CUST-001',
                            'version': initial_version,
                            'inventory_agent': 'prior inventory context',
                        }
                    return {
                        'session_id': session_id,
                        'customer_id': 'CUST-001',
                        'version': initial_version + 99,
                    }

                def fake_worker(prompt):
                    call_order.append('worker')
                    self.assertIn('prior inventory context', prompt)
                    return f"{column} output"

                workers[tool_name].side_effect = fake_worker

                captured_update_args = {}

                def fake_update(session_id, updates, expected_version, max_retries=3):
                    call_order.append('update')
                    captured_update_args['session_id'] = session_id
                    captured_update_args['updates'] = updates
                    captured_update_args['expected_version'] = expected_version
                    return {
                        'session_id': session_id,
                        'version': expected_version + 1,
                        **updates,
                    }

                with patch.object(ao, '_read_workflow_state', side_effect=fake_read), \
                     patch.object(ao, '_update_workflow_state', side_effect=fake_update):
                    result = tools[tool_name](*args)

                self.assertEqual(result, f"{column} output")
                self.assertEqual(call_order, ['read', 'worker', 'update'])
                self.assertEqual(captured_update_args['expected_version'], initial_version)
                self.assertEqual(captured_update_args['updates'], {column: f"{column} output"})

    def test_stale_version_conflict_raises_without_silent_retry(self):
        """
        _update_workflow_state must raise RuntimeError on ConditionalCheckFailedException
        instead of silently fetching a new version and retrying.
        """
        exc_cls = ao.dynamodb.meta.client.exceptions.ConditionalCheckFailedException
        mock_table = MagicMock()
        mock_table.update_item.side_effect = exc_cls(
            {'Error': {'Code': 'ConditionalCheckFailedException', 'Message': 'stale'}},
            'UpdateItem',
        )

        with patch.object(ao.dynamodb, 'Table', return_value=mock_table), \
             patch.object(ao, '_read_workflow_state') as mock_read:
            with self.assertRaises(RuntimeError) as ctx:
                ao._update_workflow_state('sess-conflict', {'inventory_agent': 'x'}, expected_version=1)

        self.assertIn('version conflict', str(ctx.exception).lower())
        mock_table.update_item.assert_called_once()
        mock_read.assert_not_called()

    def test_worker_failure_does_not_persist_state(self):
        """If a worker raises, _update_workflow_state must not be called."""
        tools, workers = self._build_orchestrator_with_mock_workers()
        workers['route_to_refund_agent'].side_effect = RuntimeError("worker crashed")

        with patch.object(ao, '_read_workflow_state', return_value={'session_id': 's1', 'customer_id': 'c1', 'version': 1}), \
             patch.object(ao, '_update_workflow_state') as mock_update:
            with self.assertRaises(RuntimeError):
                tools['route_to_refund_agent']('s1', 'c1', 'refund')

        mock_update.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
