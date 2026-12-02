import { useEffect, useRef, useState } from 'react'
import SourceExplorer from './SourceExplorer.jsx'
import TrackView from './TrackView.jsx'

function validPosition(ra, dec) {
  return (
    Number.isFinite(ra) &&
    ra >= 0 &&
    ra < 360 &&
    Number.isFinite(dec) &&
    dec >= -90 &&
    dec <= 90
  )
}

function project(ra, dec) {
  return { x: 800 * (1 - ra / 360), y: 400 * ((90 - dec) / 180) }
}

function wrappedArc(ctx, x, y, radius) {
  ctx.beginPath()
  for (const centre of [x - 800, x, x + 800]) {
    if (centre + radius < 0 || centre - radius > 800) continue
    ctx.moveTo(centre + radius, y)
    ctx.arc(centre, y, radius, 0, Math.PI * 2)
  }
}

function SkyMap({ observations, selected, onSelect, searchCentre, track }) {
  const canvas = useRef(null)
  const points = observations.map((row) => ({
    id: row.observation_id,
    ...project(row.ra_center_deg, row.dec_center_deg),
  }))
  useEffect(() => {
    const ctx = canvas.current.getContext('2d')
    ctx.fillStyle = '#101c30'
    ctx.fillRect(0, 0, 800, 400)
    ctx.strokeStyle = '#344862'
    ctx.font = '16px system-ui'
    ctx.fillStyle = '#b8c8dc'
    for (let x = 100; x < 800; x += 100) {
      ctx.strokeRect(x, 0, 0, 400)
      ctx.fillText(`${360 - (x * 360) / 800}°`, x + 4, 22)
    }
    ctx.fillText('RA 0°', 743, 22)
    for (let y = 100; y < 400; y += 100) {
      ctx.strokeRect(0, y, 800, 0)
      ctx.fillText(`Dec ${90 - (y * 180) / 400}°`, 8, y - 6)
    }
    ctx.fillStyle = '#79dce9'
    for (const point of points) {
      if (point.id === selected) continue
      wrappedArc(ctx, point.x, point.y, 4)
      ctx.fill()
    }
    const activePoint = points.find((point) => point.id === selected)
    if (activePoint) {
      ctx.fillStyle = '#ffdc9b'
      wrappedArc(ctx, activePoint.x, activePoint.y, 7)
      ctx.fill()
    }
    function drawTrackPosition(position, color, filled) {
      if (!validPosition(position?.ra_deg, position?.dec_deg)) return
      const { x, y } = project(position.ra_deg, position.dec_deg)
      wrappedArc(ctx, x, y, filled ? 5 : 8)
      if (filled) {
        ctx.fillStyle = color
        ctx.fill()
      } else {
        ctx.strokeStyle = color
        ctx.stroke()
      }
    }
    for (const epoch of track?.epochs ?? []) {
      for (const alternative of epoch.alternatives ?? []) {
        drawTrackPosition(alternative, '#f1aeff', false)
      }
    }
    for (const epoch of track?.epochs ?? []) {
      drawTrackPosition(epoch.position, '#f1aeff', true)
    }
    if (searchCentre) {
      const { x, y } = project(searchCentre.ra, searchCentre.dec)
      ctx.strokeStyle = '#fff'
      wrappedArc(ctx, x, y, 11)
      ctx.stroke()
    }
  }, [points, selected, searchCentre, track])
  return (
    <canvas
      ref={canvas}
      width={800}
      height={400}
      aria-label="Observation centers on an ICRS sky map. Use the results list to select by keyboard."
      onClick={(event) => {
        const rect = event.currentTarget.getBoundingClientRect()
        const x = event.clientX - rect.left
        const y = event.clientY - rect.top
        let nearest
        let distance = 14
        for (const point of points) {
          const dx = Math.abs((point.x * rect.width) / 800 - x)
          const separation = Math.hypot(
            Math.min(dx, rect.width - dx),
            (point.y * rect.height) / 400 - y,
          )
          if (separation < distance) {
            nearest = point
            distance = separation
          }
        }
        if (nearest) onSelect(nearest.id)
      }}
    />
  )
}

export default function App() {
  const [observations, setObservations] = useState([])
  const [track, setTrack] = useState(null)
  const [selected, setSelected] = useState(null)
  const [searchCentre, setSearchCentre] = useState(null)
  const observation = observations.find(
    (row) => row.observation_id === selected,
  )
  const [status, setStatus] = useState(
    'Enter a sky region to find observations.',
  )
  const [formError, setFormError] = useState('')
  const [nextPage, setNextPage] = useState(null)
  const [loading, setLoading] = useState(false)
  const pending = useRef(null)
  useEffect(
    () => () => {
      pending.current?.abort()
      pending.current = null
    },
    [],
  )

  function resetSearch() {
    pending.current?.abort()
    pending.current = null
    setLoading(false)
    setFormError('')
    setObservations([])
    setSelected(null)
    setSearchCentre(null)
    setNextPage(null)
    setStatus('Enter a sky region to find observations.')
  }

  async function search(event) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const ra = Number(values.get('ra_deg'))
    const dec = Number(values.get('dec_deg'))
    const radius = Number(values.get('radius_deg'))
    if (!validPosition(ra, dec) || !(radius > 0 && radius <= 180)) {
      setFormError(
        'Use RA from 0 to less than 360°, Dec from −90 to 90°, and radius above 0°.',
      )
      return
    }
    const query = new URLSearchParams({
      ra_deg: ra,
      dec_deg: dec,
      radius_deg: radius,
    })
    const start = values.get('start')
    const end = values.get('end')
    const startMs = start ? Date.parse(start + 'Z') : null
    const endMs = end ? Date.parse(end + 'Z') : null
    if (Number.isNaN(startMs) || Number.isNaN(endMs)) {
      setFormError('Enter valid UTC dates and times.')
      return
    }
    if (startMs !== null && endMs !== null && startMs >= endMs) {
      setFormError('The start time must be earlier than the end time.')
      return
    }
    if (startMs !== null) query.set('start', new Date(startMs).toISOString())
    if (endMs !== null) query.set('end', new Date(endMs).toISOString())
    for (const key of ['band', 'product']) {
      const value = values.get(key).trim()
      if (value) query.set(key, value)
    }
    setFormError('')
    await loadPage(query, [], {
      ra,
      dec,
      radius,
      start,
      end,
      band: query.get('band'),
      product: query.get('product'),
    })
  }

  async function loadPage(query, previousRows, submittedRegion) {
    pending.current?.abort()
    const controller = new AbortController()
    pending.current = controller
    setLoading(true)
    const more = query.has('offset')
    setStatus(more ? 'Loading more observations…' : 'Searching…')
    const { signal } = controller
    const timeout = setTimeout(() => controller.abort(), 15000)
    try {
      const response = await fetch(`/v1/observations?${query}`, {
        signal,
      })
      if (!response.ok) throw new Error('Search unavailable')
      const page = await response.json()
      const rows = page?.observations
      if (
        !Array.isArray(rows) ||
        rows.some(
          (row) =>
            !row ||
            ![
              'observation_id',
              'archive_id',
              'observation_time',
              'band',
              'product',
            ].every((key) => typeof row[key] === 'string' && row[key].trim()) ||
            !validPosition(row.ra_center_deg, row.dec_center_deg) ||
            (row.capabilities !== undefined &&
              (!Array.isArray(row.capabilities) ||
                row.capabilities.some((value) => typeof value !== 'string'))),
        )
      ) {
        throw new Error('Invalid observation response')
      }
      if (pending.current !== controller) return
      if (signal.aborted) throw new Error('Search timed out')
      const byId = new Map(previousRows.map((row) => [row.observation_id, row]))
      for (const row of rows) byId.set(row.observation_id, row)
      const combined = [...byId.values()]
      if (submittedRegion) {
        setSearchCentre(submittedRegion)
        setSelected(null)
      }
      setObservations(combined)
      const offset = Number(query.get('offset') ?? 0)
      setNextPage(
        Number.isSafeInteger(page.next_offset) && page.next_offset > offset
          ? new URLSearchParams({
              ...Object.fromEntries(query),
              offset: page.next_offset,
            })
          : null,
      )
      setStatus(
        combined.length
          ? `Showing ${combined.length} observations.`
          : 'No observations found.',
      )
    } catch {
      if (pending.current === controller) {
        setStatus(
          more
            ? 'Could not load the next page. Select Load more observations to retry.'
            : searchCentre
              ? 'Search failed. The previous search results are still shown.'
              : 'Observation search is unavailable. Try again.',
        )
      }
    } finally {
      clearTimeout(timeout)
      if (pending.current === controller) {
        pending.current = null
        setLoading(false)
      }
    }
  }

  return (
    <main className="app">
      <h1>SPHEREx Explorer</h1>
      <form
        onSubmit={search}
        onReset={resetSearch}
        onChange={() => setFormError('')}
      >
        <label>
          RA (°)
          <input
            name="ra_deg"
            type="number"
            min="0"
            max="360"
            step="any"
            required
          />
        </label>
        <label>
          Dec (°)
          <input
            name="dec_deg"
            type="number"
            min="-90"
            max="90"
            step="any"
            required
          />
        </label>
        <label>
          Radius (°)
          <input
            name="radius_deg"
            type="number"
            min="0"
            max="180"
            step="any"
            required
          />
        </label>
        <label>
          From (UTC)
          <input name="start" type="datetime-local" />
        </label>
        <label>
          Before (UTC)
          <input name="end" type="datetime-local" />
        </label>
        <label>
          Band
          <input name="band" maxLength={64} />
        </label>
        <label>
          Product
          <input name="product" maxLength={64} />
        </label>
        <button type="submit">Search</button>
        <button type="reset">Clear search</button>
      </form>
      {formError && <p role="alert">{formError}</p>}
      <p role="status">{status}</p>
      <SkyMap
        observations={observations}
        selected={selected}
        onSelect={setSelected}
        searchCentre={searchCentre}
        track={track}
      />
      <p className="note">
        RA decreases from left to right. North is up.
        {searchCentre && ' The white ring marks the search centre.'}
      </p>
      {track && (
        <p className="note">
          Purple dots mark track detections. Purple rings mark alternatives.
        </p>
      )}
      {searchCentre && (
        <p>
          Search region: RA {searchCentre.ra}°, Dec {searchCentre.dec}°, radius{' '}
          {searchCentre.radius}°
          {searchCentre.start &&
            ` · From ${searchCentre.start.replace('T', ' ')} UTC`}
          {searchCentre.end &&
            ` · Before ${searchCentre.end.replace('T', ' ')} UTC`}
          {searchCentre.band && ` · Band ${searchCentre.band}`}
          {searchCentre.product && ` · Product ${searchCentre.product}`}
        </p>
      )}
      {observations.length > 0 && (
        <ul aria-label="Observation results">
          {observations.map((row) => (
            <li key={row.observation_id}>
              <button
                aria-pressed={selected === row.observation_id}
                onClick={() => setSelected(row.observation_id)}
              >
                {row.archive_id}
              </button>
            </li>
          ))}
        </ul>
      )}
      {observation && (
        <section aria-labelledby="observation-details">
          <h2 id="observation-details">Selected observation</h2>
          <p>{observation.archive_id}</p>
          <dl>
            <dt>Exposure midpoint</dt>
            <dd>{observation.observation_time}</dd>
            <dt>ICRS centre</dt>
            <dd>
              RA {observation.ra_center_deg.toFixed(4)}°, Dec{' '}
              {observation.dec_center_deg.toFixed(4)}°
            </dd>
            <dt>Band</dt>
            <dd>{observation.band}</dd>
            <dt>Product</dt>
            <dd>{observation.product}</dd>
            {observation.capabilities?.length > 0 && (
              <>
                <dt>Capabilities</dt>
                <dd>{observation.capabilities.join(', ')}</dd>
              </>
            )}
          </dl>
        </section>
      )}
      {nextPage && (
        <button
          type="button"
          disabled={loading}
          onClick={() => loadPage(nextPage, observations)}
        >
          Load more observations
        </button>
      )}
      <SourceExplorer />
      <TrackView track={track} setTrack={setTrack} />
    </main>
  )
}
