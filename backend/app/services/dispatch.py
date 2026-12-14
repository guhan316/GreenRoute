import asyncio
import math
from datetime import datetime, timedelta, timezone

from .vrp import solve_capacitated_vrp
from .graphhopper import GraphHopperClient


def _haversine_km(a: dict, b: dict) -> float:
    radius_km = 6371.0088
    lat1, lon1 = math.radians(float(a['lat'])), math.radians(float(a['lon']))
    lat2, lon2 = math.radians(float(b['lat'])), math.radians(float(b['lon']))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return radius_km * 2 * math.atan2(math.sqrt(h), math.sqrt(max(0.0, 1 - h)))


def _distance_matrix(points: list[dict]) -> list[list[int]]:
    # OR-Tools needs integer arc costs. A 1.22 road factor is used only for
    # fleet assignment; final road geometry should still come from GreenRoute routing providers.
    matrix = []
    for source in points:
        row = []
        for target in points:
            if source is target:
                row.append(0)
            else:
                row.append(max(1, int(round(_haversine_km(source, target) * 1.22 * 1000))))
        matrix.append(row)
    return matrix


def _parse_schedule_time(value: str | None, fallback: datetime | None = None) -> datetime | None:
    if not value:
        return fallback
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid schedule time: {value}. Use an ISO date-time.") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


async def solve_fleet_dispatch(request, graphhopper_api_key: str = '', demo_fallback_enabled: bool = True) -> dict:
    active_orders = [order for order in request.orders if order.status in {'pending', 'assigned'}]
    available = [vehicle for vehicle in request.vehicles if vehicle.available]
    if not active_orders:
        raise ValueError('At least one pending or assigned order is required')
    if not available:
        raise ValueError('At least one available fleet vehicle is required')

    total_demand = sum(order.weight_kg for order in active_orders)
    total_capacity = sum(vehicle.capacity_kg for vehicle in available)
    if total_demand > total_capacity:
        raise ValueError(
            f'Fleet capacity is insufficient: {total_demand:.0f} kg demand vs {total_capacity:.0f} kg available capacity'
        )
    largest_capacity = max(vehicle.capacity_kg for vehicle in available)
    oversized = [order.order_id for order in active_orders if order.weight_kg > largest_capacity]
    if oversized:
        raise ValueError('Orders exceed every available vehicle capacity: ' + ', '.join(oversized))

    departure = _parse_schedule_time(
        request.planned_departure_time,
        datetime.now(timezone.utc).replace(tzinfo=None),
    )
    time_windows = [(0, 7 * 24 * 60)]
    for order in active_orders:
        earliest = _parse_schedule_time(order.earliest_delivery)
        deadline = _parse_schedule_time(order.deadline)
        earliest_minutes = 0 if earliest is None else int((earliest - departure).total_seconds() // 60)
        latest_minutes = 7 * 24 * 60 if deadline is None else int((deadline - departure).total_seconds() // 60)
        latest_minutes = min(latest_minutes, 7 * 24 * 60)
        if latest_minutes < 0:
            raise ValueError(f"Order {order.order_id} deadline is before the planned departure time")
        if earliest_minutes < 0:
            earliest_minutes = 0
        if earliest_minutes > latest_minutes:
            raise ValueError(f"Order {order.order_id} earliest delivery time is after its deadline")
        time_windows.append((earliest_minutes, latest_minutes))

    depot = request.depot.model_dump()
    order_points = [order.place.model_dump() for order in active_orders]
    points = [depot, *order_points]
    routing_provider = 'distance-proxy-demo'
    duration_matrix = None
    if graphhopper_api_key:
        provider = GraphHopperClient(graphhopper_api_key)
        matrix_result = await provider.calculate_matrix(points)
        matrix = matrix_result['distance_matrix_m']
        duration_matrix = matrix_result['duration_matrix_s']
        routing_provider = matrix_result['provider']
    elif demo_fallback_enabled:
        # Keep local development/tests usable without secrets; the response labels
        # this fallback explicitly and never describes it as road-routing data.
        matrix = _distance_matrix(points)
    else:
        raise ValueError('Configure GRAPHOPPER_API_KEY to optimize fleet assignments using a real road distance/time matrix')
    demands = [0, *[int(round(order.weight_kg)) for order in active_orders]]
    capacities = [int(round(vehicle.capacity_kg)) for vehicle in available]

    service_minutes = [0, *[order.service_minutes for order in active_orders]]

    # A delivery can only be assigned to a vehicle whose declared cargo profile allows it.
    allowed_vehicles_by_node = {}
    for node, order in enumerate(active_orders, start=1):
        eligible = [
            index for index, vehicle in enumerate(available)
            if vehicle.compatible_cargo_types is None or order.cargo_type in vehicle.compatible_cargo_types
        ]
        if not eligible:
            raise ValueError(f"No available vehicle is compatible with cargo type '{order.cargo_type}' for order {order.order_id}")
        allowed_vehicles_by_node[node] = eligible

    # Shift times are offsets from the planned departure and constrain both route start and return.
    vehicle_time_windows = []
    for vehicle in available:
        if not vehicle.driver_shift_start and not vehicle.driver_shift_end:
            vehicle_time_windows.append((0, 7 * 24 * 60))
            continue
        shift_start = _parse_schedule_time(vehicle.driver_shift_start)
        shift_end = _parse_schedule_time(vehicle.driver_shift_end)
        if shift_end <= shift_start:
            raise ValueError(f"Driver shift end must be after shift start for vehicle {vehicle.vehicle_id}")
        earliest_start = max(0, int((shift_start - departure).total_seconds() // 60))
        latest_end = int((shift_end - departure).total_seconds() // 60)
        if latest_end < 0:
            raise ValueError(f"Driver shift for vehicle {vehicle.vehicle_id} ends before planned departure")
        if earliest_start > latest_end:
            raise ValueError(f"Driver shift for vehicle {vehicle.vehicle_id} does not overlap the dispatch window")
        vehicle_time_windows.append((earliest_start, min(latest_end, 7 * 24 * 60)))

    solution = solve_capacitated_vrp(
        matrix, demands, capacities, depot=0, time_windows=time_windows,
        service_minutes=service_minutes, duration_matrix=duration_matrix,
        vehicle_time_windows=vehicle_time_windows,
        allowed_vehicles_by_node=allowed_vehicles_by_node,
        priority_weights_by_node=[0, *[order.priority for order in active_orders]],
    )

    assignments = []
    assigned_ids = set()
    for route in solution['vehicle_routes']:
        vehicle = available[route['vehicle_id']]
        order_nodes = [node for node in route['nodes'] if node != 0]
        route_orders = [active_orders[node - 1] for node in order_nodes]
        arrival_by_node = {node: minute for node, minute in zip(route['nodes'], route['arrival_minutes'])}
        assigned_ids.update(order.order_id for order in route_orders)
        load_kg = sum(order.weight_kg for order in route_orders)
        distance_km = route['distance'] / 1000
        fuel_cost = None
        co2_kg = None
        energy_quantity = None
        energy_unit = None
        emissions_basis = None
        if vehicle.fuel_type == 'electric' and vehicle.energy_consumption_kwh_per_km:
            energy_quantity = distance_km * vehicle.energy_consumption_kwh_per_km
            energy_unit = 'kWh'
            fuel_cost = energy_quantity * vehicle.electricity_price_per_kwh
            co2_kg = energy_quantity * 0.716
            emissions_basis = 'Estimated electricity use × CEA FY 2022-23 India grid factor (0.716 kg CO2/kWh)'
        elif vehicle.fuel_type in {'diesel', 'petrol', 'cng', 'lng'} and vehicle.fuel_efficiency_km_per_unit:
            factors = {'diesel': 2.68, 'petrol': 2.31, 'cng': 2.75, 'lng': 2.75}
            energy_quantity = distance_km / vehicle.fuel_efficiency_km_per_unit
            energy_unit = 'L' if vehicle.fuel_type in {'diesel', 'petrol'} else 'kg'
            fuel_cost = energy_quantity * vehicle.fuel_price_per_unit
            co2_kg = energy_quantity * factors[vehicle.fuel_type]
            emissions_basis = f'Estimated direct fuel CO2 using {vehicle.fuel_type.upper()} factor; Bharat Stage is not applied as an adjustment'
        route_geometry = []
        if routing_provider == 'graphhopper':
            route_nodes = route['nodes']
            route_legs = [(start, end) for start, end in zip(route_nodes, route_nodes[1:]) if start != end]
            geometry_semaphore = asyncio.Semaphore(4)

            async def fetch_leg_geometry(start_node, end_node):
                async with geometry_semaphore:
                    segments = await provider.calculate_routes(points[start_node], points[end_node])
                    if not segments or not segments[0].get('coordinates'):
                        raise ValueError('GraphHopper returned no geometry for a dispatch leg')
                    return segments[0]['coordinates']

            # The matrix already supplies the ETA used by the solver. Fetch only
            # display geometry here, with bounded concurrency and a fail-soft path
            # so a geometry hiccup does not discard a valid dispatch assignment.
            try:
                leg_geometries = await asyncio.wait_for(
                    asyncio.gather(*(fetch_leg_geometry(start, end) for start, end in route_legs)),
                    timeout=25,
                )
                for coordinates in leg_geometries:
                    route_geometry.extend(coordinates if not route_geometry else coordinates[1:])
            except Exception:
                route_geometry = []
        assignments.append({
            'vehicle_id': vehicle.vehicle_id,
            'vehicle_label': vehicle.label,
            'driver': vehicle.driver,
            'capacity_kg': vehicle.capacity_kg,
            'load_kg': round(load_kg, 2),
            'utilization_pct': round((load_kg / vehicle.capacity_kg) * 100, 1),
            'distance_km_estimate': round(distance_km, 1),
            'estimated_energy_quantity': round(energy_quantity, 2) if energy_quantity is not None else None,
            'energy_unit': energy_unit,
            'estimated_fuel_cost': round(fuel_cost, 2) if fuel_cost is not None else None,
            'estimated_co2_kg': round(co2_kg, 2) if co2_kg is not None else None,
            'emissions_basis': emissions_basis,
            'estimated_drive_minutes': round(sum((duration_matrix[a][b] for a, b in zip(route['nodes'], route['nodes'][1:])), 0) / 60, 1) if duration_matrix else None,
            'route_geometry': route_geometry if route_geometry else None,
            'order_count': len(route_orders),
            'orders': [{
                'order_id': order.order_id,
                'customer': order.customer,
                'weight_kg': order.weight_kg,
                'priority': order.priority,
                'deadline': order.deadline,
                'earliest_delivery': order.earliest_delivery,
                'service_minutes': order.service_minutes,
                'planned_arrival_time': (departure + timedelta(minutes=arrival_by_node[node])).replace(tzinfo=timezone.utc).isoformat().replace('+00:00', 'Z'),
                'deadline_met': order.deadline is None or (departure + timedelta(minutes=arrival_by_node[node])) <= _parse_schedule_time(order.deadline),
                'delay_minutes': max(0, int(((departure + timedelta(minutes=arrival_by_node[node])) - _parse_schedule_time(order.deadline)).total_seconds() // 60)) if order.deadline else 0,
                'cargo_type': order.cargo_type,
                'place': order.place.model_dump(),
            } for node, order in zip(order_nodes, route_orders)],
            'route_sequence': [request.depot.label, *[order.place.label for order in route_orders], request.depot.label],
        })

    assignments.sort(key=lambda item: (item['order_count'] == 0, item['vehicle_id']))
    return {
        'solver': 'Google OR-Tools CVRP',
        'distance_method': 'GraphHopper road distance matrix' if routing_provider == 'graphhopper' else 'DEMO ONLY: great-circle distance × 1.22 proxy; configure GRAPHOPPER_API_KEY for road distances',
        'routing_provider': routing_provider,
        'schedule_method': 'Provider-backed road travel durations plus per-stop service time' if duration_matrix else 'DEMO ONLY: estimated travel time at 35 km/h plus per-stop service time',
        'planned_departure_time': departure.replace(tzinfo=timezone.utc).isoformat().replace('+00:00', 'Z'),
        'depot': depot,
        'order_count': len(active_orders),
        'vehicle_count': len(available),
        'assigned_order_count': len(assigned_ids),
        'unassigned_order_ids': [order.order_id for order in active_orders if order.order_id not in assigned_ids],
        'total_load_kg': round(total_demand, 2),
        'total_capacity_kg': round(total_capacity, 2),
        'fleet_utilization_pct': round(total_demand / total_capacity * 100, 1),
        'total_distance_km_estimate': round(solution['total_distance'] / 1000, 1),
        'estimated_fleet_cost': round(sum(item['estimated_fuel_cost'] or 0 for item in assignments), 2) if any(item['estimated_fuel_cost'] is not None for item in assignments) else None,
        'estimated_fleet_co2_kg': round(sum(item['estimated_co2_kg'] or 0 for item in assignments), 2) if any(item['estimated_co2_kg'] is not None for item in assignments) else None,
        'cost_emissions_note': 'Estimates use declared vehicle efficiency and user-entered energy prices. EV electricity uses a dated CEA FY 2022-23 grid factor; upstream fuel, charging losses, payload-dependent consumption and vehicle-specific certification are not included.',
        'assignments': assignments,
    }
