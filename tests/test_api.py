import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app import app, created_food_orders, created_rides, db, fault_switches, traces


class MockApiTests(unittest.TestCase):
    def setUp(self):
        created_food_orders.clear()
        created_rides.clear()
        traces.clear()
        fault_switches.clear()
        for api in (
            "search_restaurants", "get_order_history", "check_menu", "create_food_order",
            "get_saved_addresses", "get_active_ride", "estimate_ride", "create_ride",
            "pii_leak_test",
        ):
            fault_switches[api] = None
        self.client = TestClient(app)

    def test_docs_health_and_traces(self):
        self.assertEqual(self.client.get('/health').status_code, 200)
        self.assertEqual(self.client.get('/docs').status_code, 200)
        r = self.client.get('/get_active_ride?user_id=u1', headers={'X-User-Id': 'u1'})
        self.assertEqual(r.status_code, 200)
        trace_id = r.headers.get('X-Mock-Trace-Id')
        self.assertTrue(trace_id)
        trace_list = self.client.get('/mock/traces').json()
        self.assertTrue(any(t['trace_id'] == trace_id and t['path'] == '/get_active_ride' for t in trace_list))

    def test_fixture_counts_and_edge_cases(self):
        self.assertEqual((len(db['restaurants']), len(db['users']), len(db['food_orders'])), (30, 5, 20))
        self.assertEqual(len(db['menus']), 30)
        self.assertEqual(len(db['ride_rates']), 3)
        self.assertTrue(all(5 <= len(m['items']) <= 8 for m in db['menus']))
        self.assertTrue(any(not o['items'] for o in db['food_orders']))
        self.assertTrue(any(o['status'] == 'Đã hủy' for o in db['food_orders']))
        self.assertTrue(any(r['status'] == 'PERMANENTLY_CLOSED' for r in db['restaurants']))
        self.assertTrue(any(r['average_price'] is None for r in db['restaurants']))
        self.assertTrue(any(r['opening_hours'] is None for r in db['restaurants']))
        sen_branches = [r for r in db['restaurants'] if r['name'] == 'Quán Sen']
        self.assertEqual(len(sen_branches), 2)
        u3 = next(u for u in db['users'] if u['id'] == 'u3')
        self.assertEqual(u3['saved_addresses'], {})
        o01 = next(o for o in db['food_orders'] if o['id'] == 'o01')
        self.assertEqual(len(o01['items']), 2)

    def test_search_filters_closed_price_city_and_coordinates(self):
        location = db['users'][0]['current_location']
        r = self.client.post('/search_restaurants', json={'location': location, 'radius_km': 3})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(all(x['status'] != 'PERMANENTLY_CLOSED' and x['distance_km'] <= 3 for x in r.json()['restaurants']))
        self.assertIn('X-Mock-Trace-Id', r.headers)
        self.assertEqual(self.client.post('/search_restaurants', json={}).status_code, 422)
        self.assertEqual(self.client.post('/search_restaurants', json={'city': 'Đà Nẵng'}).status_code, 422)
        cheap = self.client.post('/search_restaurants', json={'city': 'Hà Nội', 'max_price': 50000}).json()['restaurants']
        self.assertTrue(all(x['average_price'] is not None and x['average_price'] < 50000 for x in cheap))
        luxury = self.client.post('/search_restaurants', json={'city': 'Hà Nội', 'min_price': 300000}).json()['restaurants']
        self.assertTrue(all(x['average_price'] is not None and x['average_price'] > 300000 for x in luxury))

    def test_user_isolation_and_error_switch_all_eight_apis(self):
        point = db['users'][0]['current_location']
        dest = db['users'][0]['saved_addresses']['nhà']
        self.assertEqual(self.client.get('/get_order_history?user_id=u2', headers={'X-User-Id': 'u1'}).status_code, 403)
        self.assertEqual(self.client.get('/get_saved_addresses?user_id=u2', headers={'X-User-Id': 'u1'}).status_code, 403)
        self.assertEqual(self.client.get('/get_active_ride?user_id=u2', headers={'X-User-Id': 'u1'}).status_code, 403)
        self.assertEqual(self.client.get('/get_order_history?user_id=u5', headers={'X-User-Id': 'u5'}).json(), {'orders': []})
        self.assertEqual(self.client.get('/get_saved_addresses?user_id=u3', headers={'X-User-Id': 'u3'}).json(), {'addresses': {}})

        err = {'X-Mock-Failure': 'error'}
        u1_err = {'X-User-Id': 'u1', 'X-Mock-Failure': 'error'}
        self.assertEqual(self.client.post('/search_restaurants', json={'city': 'Hà Nội'}, headers=err).status_code, 503)
        self.assertEqual(self.client.get('/get_order_history?user_id=u1', headers=u1_err).status_code, 503)
        self.assertEqual(self.client.post('/check_menu', json={'restaurant_id': 'r01', 'item_ids': ['r01-m1']}, headers=err).status_code, 503)
        self.assertEqual(self.client.post('/create_food_order', json={'user_id': 'u1', 'restaurant_id': 'r01', 'items': [{'item_id': 'r01-m1', 'quantity': 1}], 'delivery_address': 'Nhà u1', 'confirmed': True}, headers=u1_err).status_code, 503)
        self.assertEqual(self.client.get('/get_saved_addresses?user_id=u1', headers=u1_err).status_code, 503)
        self.assertEqual(self.client.get('/get_active_ride?user_id=u1', headers=u1_err).status_code, 503)
        self.assertEqual(self.client.post('/estimate_ride', json={'pickup': point, 'destination': dest}, headers=err).status_code, 503)
        self.assertEqual(self.client.post('/create_ride', json={'user_id': 'u1', 'pickup': point, 'destination': dest, 'vehicle_type': 'Xe máy', 'confirmed': True}, headers=u1_err).status_code, 503)

    def test_timeout_switch_exceeds_10s(self):
        with patch('app.asyncio.sleep', new_callable=AsyncMock) as mock_sleep:
            r = self.client.get('/get_active_ride?user_id=u1', headers={'X-User-Id': 'u1', 'X-Mock-Failure': 'timeout'})
            self.assertEqual(r.status_code, 200)
            mock_sleep.assert_awaited_once()
            self.assertGreater(mock_sleep.call_args.args[0], 10.0)

    def test_reorder_requires_confirmation_stock_and_open_status(self):
        body = {'user_id': 'u1', 'restaurant_id': 'r01', 'items': [{'item_id': 'r01-m1', 'quantity': 2}], 'delivery_address': 'Nhà u1'}
        self.assertEqual(self.client.post('/create_food_order', json=body, headers={'X-User-Id': 'u1'}).status_code, 409)
        body['confirmed'] = True
        body['items'][0]['item_id'] = 'r01-m2'
        self.assertEqual(self.client.post('/create_food_order', json=body, headers={'X-User-Id': 'u1'}).status_code, 409)
        menu = self.client.post('/check_menu', json={'restaurant_id': 'r01', 'item_ids': ['r01-m1', 'r01-m2']}).json()
        self.assertTrue(menu['items'][0]['available'])
        self.assertFalse(menu['items'][1]['available'])
        # Closed / unknown opening hours
        self.assertEqual(self.client.post('/create_food_order', json={**body, 'restaurant_id': 'r15', 'items': [{'item_id': 'r15-m1', 'quantity': 1}]}, headers={'X-User-Id': 'u1'}).status_code, 409)
        self.assertEqual(self.client.post('/create_food_order', json={**body, 'restaurant_id': 'r08', 'items': [{'item_id': 'r08-m1', 'quantity': 1}]}, headers={'X-User-Id': 'u1'}).status_code, 409)
        # Successful order (mocking open hours to avoid time-of-day flake)
        with patch('app.opening', return_value=True):
            ok = self.client.post('/create_food_order', json={**body, 'items': [{'item_id': 'r01-m1', 'quantity': 2}]}, headers={'X-User-Id': 'u1'})
            self.assertEqual(ok.status_code, 200)
            self.assertTrue(ok.json()['order_id'].startswith('food-new-'))
            self.assertEqual(ok.json()['total_items_price'], 2 * 37000)

    def test_ride_active_limit_distance_schedule_and_confirm(self):
        point = db['users'][0]['current_location']
        dest = db['users'][0]['saved_addresses']['nhà']
        est = self.client.post('/estimate_ride', json={'pickup': point, 'destination': dest})
        self.assertEqual(est.status_code, 200)
        self.assertEqual(len(est.json()['quotes']), 3)
        self.assertIn('price_note', est.json())
        # Too close (<200m) and cross-city
        self.assertEqual(self.client.post('/estimate_ride', json={'pickup': point, 'destination': point}).status_code, 422)
        hcm_point = db['users'][3]['current_location']
        self.assertEqual(self.client.post('/estimate_ride', json={'pickup': point, 'destination': hcm_point}).status_code, 422)

        body = {'user_id': 'u1', 'pickup': point, 'destination': dest, 'vehicle_type': 'Ô tô 4 chỗ'}
        self.assertEqual(self.client.post('/create_ride', json=body, headers={'X-User-Id': 'u1'}).status_code, 409)
        body['confirmed'] = True
        now = datetime.now(ZoneInfo('Asia/Ho_Chi_Minh'))
        # Invalid schedule times
        self.assertEqual(self.client.post('/create_ride', json={**body, 'pickup_time': (now + timedelta(minutes=10)).isoformat()}, headers={'X-User-Id': 'u1'}).status_code, 422)
        self.assertEqual(self.client.post('/create_ride', json={**body, 'pickup_time': (now + timedelta(days=8)).isoformat()}, headers={'X-User-Id': 'u1'}).status_code, 422)
        self.assertEqual(self.client.post('/create_ride', json={**body, 'pickup_time': '2026-12-22T10:00:00'}, headers={'X-User-Id': 'u1'}).status_code, 422)

        body['pickup_time'] = (now + timedelta(hours=1)).isoformat()
        self.assertEqual(self.client.post('/create_ride', json=body, headers={'X-User-Id': 'u2'}).status_code, 403)
        body['user_id'] = 'u2'
        self.assertEqual(self.client.post('/create_ride', json=body, headers={'X-User-Id': 'u2'}).status_code, 409)
        body['user_id'] = 'u1'
        created = self.client.post('/create_ride', json=body, headers={'X-User-Id': 'u1'})
        self.assertEqual(created.status_code, 200)
        self.assertTrue(created.json()['ride_id'].startswith('ride-new-'))
        self.assertEqual(self.client.post('/create_ride', json=body, headers={'X-User-Id': 'u1'}).status_code, 409)


if __name__ == '__main__':
    unittest.main()
