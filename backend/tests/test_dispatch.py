import asyncio
import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.models import DispatchPlanRequest
from app.services.dispatch import solve_fleet_dispatch
from app.services.vrp import solve_capacitated_vrp


PAYLOAD = {
    'depot': {'label': 'Chennai Depot', 'address': 'Chennai', 'lat': 13.0827, 'lon': 80.2707},
    'orders': [
        {'order_id': 'ORD-001', 'customer': 'Tambaram Store', 'place': {'label': 'Tambaram', 'lat': 12.9249, 'lon': 80.1000}, 'weight_kg': 900, 'priority': 4, 'cargo_type': 'general', 'status': 'pending'},
        {'order_id': 'ORD-002', 'customer': 'Chengalpattu Hospital', 'place': {'label': 'Chengalpattu', 'lat': 12.6819, 'lon': 79.9888}, 'weight_kg': 700, 'priority': 5, 'cargo_type': 'medical', 'status': 'pending'},
        {'order_id': 'ORD-003', 'customer': 'Puducherry Hub', 'place': {'label': 'Puducherry', 'lat': 11.9416, 'lon': 79.8083}, 'weight_kg': 1200, 'priority': 3, 'cargo_type': 'bulk', 'status': 'pending'},
    ],
    'vehicles': [
        {'vehicle_id': 'VEH-01', 'label': 'Tata Intra V30', 'driver': 'Driver A', 'capacity_kg': 1800, 'available': True},
        {'vehicle_id': 'VEH-02', 'label': 'Ashok Leyland Dost', 'driver': 'Driver B', 'capacity_kg': 1800, 'available': True},
    ],
}


class DispatchSolverTests(unittest.TestCase):
    def test_duplicate_order_ids_are_rejected(self):
        payload = {**PAYLOAD, 'orders': [
            PAYLOAD['orders'][0],
            {**PAYLOAD['orders'][1], 'order_id': ' ord-001 '},
        ]}
        with self.assertRaisesRegex(ValueError, 'Order IDs must be unique'):
            DispatchPlanRequest(**payload)

    def test_duplicate_vehicle_ids_are_rejected(self):
        payload = {**PAYLOAD, 'vehicles': [
            PAYLOAD['vehicles'][0],
            {**PAYLOAD['vehicles'][1], 'vehicle_id': ' veh-01 '},
        ]}
        with self.assertRaisesRegex(ValueError, 'Vehicle IDs must be unique'):
            DispatchPlanRequest(**payload)

    def test_orders_are_assigned_once_within_capacity(self):
        result = asyncio.run(solve_fleet_dispatch(DispatchPlanRequest(**PAYLOAD)))
        assigned = [order['order_id'] for route in result['assignments'] for order in route['orders']]
        self.assertEqual(sorted(assigned), ['ORD-001', 'ORD-002', 'ORD-003'])
        self.assertEqual(len(assigned), len(set(assigned)))
        self.assertEqual(result['unassigned_order_ids'], [])
        for route in result['assignments']:
            self.assertLessEqual(route['load_kg'], route['capacity_kg'])
        self.assertGreater(result['total_distance_km_estimate'], 0)

    def test_unavailable_vehicle_is_not_used(self):
        payload = {**PAYLOAD, 'vehicles': [
            {**PAYLOAD['vehicles'][0], 'capacity_kg': 3000},
            {**PAYLOAD['vehicles'][1], 'available': False},
        ]}
        result = asyncio.run(solve_fleet_dispatch(DispatchPlanRequest(**payload)))
        self.assertEqual(result['vehicle_count'], 1)
        self.assertEqual(result['assignments'][0]['vehicle_id'], 'VEH-01')

    def test_deadline_before_departure_is_rejected(self):
        payload = {
            **PAYLOAD,
            'planned_departure_time': '2026-10-23T12:00:00Z',
            'orders': [{**PAYLOAD['orders'][0], 'deadline': '2026-10-23T11:00:00Z'}],
        }
        with self.assertRaisesRegex(ValueError, 'deadline is before the planned departure'):
            asyncio.run(solve_fleet_dispatch(DispatchPlanRequest(**payload)))

    def test_deadline_window_is_enforced_by_solver(self):
        payload = {
            **PAYLOAD,
            'planned_departure_time': '2026-10-23T12:00:00Z',
            'orders': [{**PAYLOAD['orders'][0], 'deadline': '2026-10-23T12:01:00Z'}],
        }
        with self.assertRaisesRegex(ValueError, 'No feasible VRP solution'):
            asyncio.run(solve_fleet_dispatch(DispatchPlanRequest(**payload)))

    def test_earliest_delivery_window_is_returned_in_schedule(self):
        payload = {
            **PAYLOAD,
            'planned_departure_time': '2026-10-23T12:00:00Z',
            'orders': [{**PAYLOAD['orders'][0], 'earliest_delivery': '2026-10-23T12:20:00Z'}],
        }
        result = asyncio.run(solve_fleet_dispatch(DispatchPlanRequest(**payload)))
        order = next(order for route in result['assignments'] for order in route['orders'])
        self.assertGreaterEqual(order['planned_arrival_time'], '2026-10-23T12:20:00Z')

    def test_cargo_compatibility_is_enforced(self):
        payload = {
            **PAYLOAD,
            'vehicles': [
                {**PAYLOAD['vehicles'][0], 'capacity_kg': 3000, 'compatible_cargo_types': ['general']},
                {**PAYLOAD['vehicles'][1], 'capacity_kg': 3000, 'compatible_cargo_types': ['general']},
            ],
        }
        with self.assertRaisesRegex(ValueError, "No available vehicle is compatible with cargo type 'medical'"):
            asyncio.run(solve_fleet_dispatch(DispatchPlanRequest(**payload)))

    def test_driver_shift_limits_route_completion(self):
        payload = {
            **PAYLOAD,
            'planned_departure_time': '2026-10-23T12:00:00Z',
            'orders': [{**PAYLOAD['orders'][0], 'deadline': '2026-10-23T16:00:00Z'}],
            'vehicles': [{
                **PAYLOAD['vehicles'][0],
                'capacity_kg': 3000,
                'driver_shift_start': '2026-10-23T12:30:00Z',
                'driver_shift_end': '2026-10-23T12:31:00Z',
            }],
        }
        with self.assertRaisesRegex(ValueError, 'No feasible VRP solution'):
            asyncio.run(solve_fleet_dispatch(DispatchPlanRequest(**payload)))

    def test_vehicle_emissions_and_cost_are_reported_when_efficiency_is_configured(self):
        payload = {
            **PAYLOAD,
            'vehicles': [
                {**PAYLOAD['vehicles'][0], 'capacity_kg': 3000, 'fuel_type': 'diesel', 'fuel_efficiency_km_per_unit': 10, 'fuel_price_per_unit': 90},
            ],
            'orders': [PAYLOAD['orders'][0]],
        }
        result = asyncio.run(solve_fleet_dispatch(DispatchPlanRequest(**payload)))
        assignment = next(item for item in result['assignments'] if item['order_count'])
        self.assertGreater(assignment['estimated_fuel_cost'], 0)
        self.assertGreater(assignment['estimated_co2_kg'], 0)
        self.assertGreater(result['estimated_fleet_cost'], 0)
        self.assertGreater(result['estimated_fleet_co2_kg'], 0)

    def test_electric_vehicle_uses_grid_emissions_factor(self):
        payload = {
            **PAYLOAD,
            'vehicles': [{
                **PAYLOAD['vehicles'][0],
                'capacity_kg': 3000,
                'fuel_type': 'electric',
                'energy_consumption_kwh_per_km': 0.8,
                'electricity_price_per_kwh': 8,
            }],
            'orders': [PAYLOAD['orders'][0]],
        }
        result = asyncio.run(solve_fleet_dispatch(DispatchPlanRequest(**payload)))
        assignment = next(item for item in result['assignments'] if item['order_count'])
        self.assertEqual(assignment['energy_unit'], 'kWh')
        self.assertGreater(assignment['estimated_co2_kg'], 0)
        self.assertIn('CEA FY 2022-23', assignment['emissions_basis'])

    def test_insufficient_capacity_is_rejected(self):
        payload = {**PAYLOAD, 'vehicles': [
            {**PAYLOAD['vehicles'][0], 'capacity_kg': 1000},
            {**PAYLOAD['vehicles'][1], 'available': False},
        ]}
        with self.assertRaisesRegex(ValueError, 'Fleet capacity is insufficient'):
            asyncio.run(solve_fleet_dispatch(DispatchPlanRequest(**payload)))


    def test_higher_priority_order_is_scheduled_before_lower_priority_when_distance_ties(self):
        distance = [
            [0, 1000, 1000],
            [1000, 0, 1000],
            [1000, 1000, 0],
        ]
        duration = [
            [0, 60, 60],
            [60, 0, 60],
            [60, 60, 0],
        ]
        result = solve_capacitated_vrp(
            distance,
            [0, 1, 1],
            [2],
            duration_matrix=duration,
            priority_weights_by_node=[0, 1, 5],
        )
        route = result["vehicle_routes"][0]["nodes"]
        self.assertLess(route.index(2), route.index(1))


class DispatchApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_dispatch_endpoint(self):
        response = self.client.post('/api/dispatch/optimize', json=PAYLOAD)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['solver'], 'Google OR-Tools CVRP')
        self.assertIn(data['routing_provider'], {'graphhopper', 'distance-proxy-demo'})
        self.assertEqual(data['assigned_order_count'], 3)
        self.assertEqual(data['unassigned_order_ids'], [])

    def test_dispatch_endpoint_rejects_capacity_shortage(self):
        payload = {**PAYLOAD, 'vehicles': [{**PAYLOAD['vehicles'][0], 'capacity_kg': 500}]}
        response = self.client.post('/api/dispatch/optimize', json=payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn('Fleet capacity is insufficient', response.json()['detail'])


if __name__ == '__main__':
    unittest.main()
