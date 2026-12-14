import { useEffect, useRef, useState } from 'react'
import './FleetDispatchMap.css'

const ROUTE_COLORS = ['#35df8a', '#4c9dff', '#f4b84a', '#c28cff', '#ff8d75', '#54d4cf', '#f06aa8', '#a7d65c', '#e39a45', '#8aa7ff']

function safePopup(title, detail) {
  const wrapper = document.createElement('div')
  const heading = document.createElement('strong')
  const description = document.createElement('span')
  heading.textContent = title
  description.textContent = detail || ''
  wrapper.append(heading, document.createElement('br'), description)
  return wrapper
}

export default function FleetDispatchMap({ assignments = [], depot, routingProvider }) {
  const containerRef = useRef(null)
  const mapRef = useRef(null)
  const layerRef = useRef(null)
  const [ready, setReady] = useState(false)
  const [mapError, setMapError] = useState('')

  useEffect(() => {
    const L = window.L
    if (!containerRef.current || !L) {
      setMapError('The map library is unavailable. Dispatch results are still listed below.')
      return undefined
    }

    let map
    try {
      map = L.map(containerRef.current, { center: [22.6, 78.9629], zoom: 5, zoomControl: true, preferCanvas: true })
      L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 19,
        attribution: '&copy; OpenStreetMap contributors',
      }).addTo(map)
      layerRef.current = L.layerGroup().addTo(map)
      mapRef.current = map
      setReady(true)
    } catch {
      setMapError('The interactive map could not start. Dispatch results are still listed below.')
      return undefined
    }

    const observer = new ResizeObserver(() => map.invalidateSize(false))
    observer.observe(containerRef.current)
    requestAnimationFrame(() => map.invalidateSize())

    return () => {
      observer.disconnect()
      setReady(false)
      layerRef.current = null
      mapRef.current = null
      map.remove()
    }
  }, [])

  useEffect(() => {
    const L = window.L
    const map = mapRef.current
    const layer = layerRef.current
    if (!ready || !L || !map || !layer) return

    layer.clearLayers()
    const bounds = []
    const addPoint = (place, title, detail, color, radius = 7) => {
      if (!Number.isFinite(Number(place?.lat)) || !Number.isFinite(Number(place?.lon))) return
      const point = [Number(place.lat), Number(place.lon)]
      bounds.push(point)
      L.circleMarker(point, {
        radius,
        color: '#f4fff9',
        weight: 2,
        fillColor: color,
        fillOpacity: 1,
      }).bindPopup(safePopup(title, detail)).addTo(layer)
    }

    addPoint(depot, 'Dispatch depot', depot?.address || depot?.label || '', '#35df8a', 9)

    assignments.forEach((assignment, index) => {
      const color = ROUTE_COLORS[index % ROUTE_COLORS.length]
      const coordinates = Array.isArray(assignment.route_geometry)
        ? assignment.route_geometry
          .filter(point => Array.isArray(point) && point.length >= 2 && Number.isFinite(Number(point[0])) && Number.isFinite(Number(point[1])))
          .map(([lon, lat]) => [Number(lat), Number(lon)])
        : []

      if (coordinates.length > 1) {
        L.polyline(coordinates, { color: '#08150f', weight: 8, opacity: 0.7, lineCap: 'round' }).addTo(layer)
        L.polyline(coordinates, { color, weight: 4.5, opacity: 0.96, lineCap: 'round' })
          .bindTooltip(assignment.vehicle_id, { sticky: true })
          .addTo(layer)
        bounds.push(...coordinates)
      }

      ;(assignment.orders || []).forEach(order => {
        addPoint(order.place, order.order_id, `${order.customer || 'Delivery'} · ${order.place?.label || ''} · ${order.weight_kg} kg`, color, 6)
      })
    })

    if (bounds.length > 1) {
      map.fitBounds(L.latLngBounds(bounds), { padding: [36, 36], maxZoom: 12, animate: false })
    } else if (bounds.length === 1) {
      map.setView(bounds[0], 12, { animate: false })
    }
  }, [assignments, depot, ready])

  const hasRoadGeometry = assignments.some(item => Array.isArray(item.route_geometry) && item.route_geometry.length > 1)

  return (
    <section className="fleet-map-panel" aria-label="Fleet dispatch routes map">
      <div className="fleet-map-heading">
        <div><strong>Fleet route map</strong><small>Each colour represents a different vehicle assignment.</small></div>
        <span>{hasRoadGeometry ? 'Provider road geometry' : 'Stop locations only'}</span>
      </div>
      <div className="fleet-dispatch-map-wrap">
        <div ref={containerRef} className="fleet-dispatch-map" />
        {mapError && <div className="fleet-map-fallback" role="status">{mapError}</div>}
        {!mapError && !hasRoadGeometry && <div className="fleet-map-fallback" role="note">{routingProvider === 'distance-proxy-demo' ? 'Demo mode is using stop locations only. Configure GRAPHOPPER_API_KEY to display provider-routed fleet paths.' : 'Provider road geometry could not be loaded for this result. Dispatch assignments and matrix-based ETA are still available.'}</div>}
      </div>
      <div className="fleet-map-legend">
        <span><i className="fleet-depot-dot" />Depot</span>
        {assignments.filter(item => item.order_count).map((item, index) => (
          <span key={item.vehicle_id}><i style={{ background: ROUTE_COLORS[index % ROUTE_COLORS.length] }} />{item.vehicle_id}</span>
        ))}
      </div>
    </section>
  )
}
