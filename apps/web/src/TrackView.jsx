import { useEffect, useRef, useState } from 'react'

function validPosition(position) {
  return (
    Number.isFinite(position?.ra_deg) &&
    position.ra_deg >= 0 &&
    position.ra_deg < 360 &&
    Number.isFinite(position.dec_deg) &&
    Math.abs(position.dec_deg) <= 90
  )
}

// rate ± 1 sigma from the covariance diagonal; "—" when no fit is stored
function rate(value, variance) {
  const shown = Number(value.toFixed(3))
  return Number.isFinite(variance) && variance >= 0
    ? `${shown} ± ${Number(Math.sqrt(variance).toFixed(3))}`
    : `${shown} (uncertainty —)`
}

function positionLabel(position) {
  return position
    ? `RA ${position.ra_deg}°, Dec ${position.dec_deg}°`
    : 'No detection'
}

export default function TrackView({ track, setTrack }) {
  const [status, setStatus] = useState('')
  const pending = useRef(null)
  useEffect(() => () => pending.current?.abort(), [])

  async function lookup(event) {
    event.preventDefault()
    const id = new FormData(event.currentTarget).get('track').trim()
    pending.current?.abort()
    pending.current = null
    if (!/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(id)) {
      setStatus('Enter a valid track UUID.')
      return
    }
    const controller = new AbortController()
    pending.current = controller
    const timeout = setTimeout(() => controller.abort(), 15000)
    setStatus('Loading track…')
    try {
      const response = await fetch(`/v1/tracks/${id}`, {
        signal: controller.signal,
      })
      if (!response.ok) {
        if (pending.current === controller) {
          setStatus(
            response.status === 404
              ? 'Track not found.'
              : 'Track lookup is unavailable.',
          )
        }
        return
      }
      const result = await response.json()
      if (
        result?.track_id !== id.toLowerCase() ||
        typeof result.review_state !== 'string' ||
        typeof result.provisional !== 'boolean' ||
        !Array.isArray(result.flags) ||
        result.flags.some((flag) => typeof flag !== 'string') ||
        !Array.isArray(result.epochs) ||
        !result.epochs.every(
          (epoch) =>
            epoch &&
            typeof epoch.observation_id === 'string' &&
            typeof epoch.midpoint === 'string' &&
            (epoch.position == null || validPosition(epoch.position)) &&
            Array.isArray(epoch.alternatives) &&
            epoch.alternatives.every(validPosition),
        )
      ) {
        throw new Error('Invalid track response')
      }
      if (pending.current !== controller) return
      if (controller.signal.aborted) throw new Error('Track lookup timed out')
      setTrack(result)
      setStatus('')
    } catch {
      if (pending.current === controller)
        setStatus('Could not load the track. Try again.')
    } finally {
      clearTimeout(timeout)
      if (pending.current === controller) pending.current = null
    }
  }

  return (
    <section aria-labelledby="track-view-title">
      <h2 id="track-view-title">Candidate track</h2>
      <form onSubmit={lookup}>
        <label>
          Track UUID
          <input name="track" maxLength={36} required />
        </label>
        <button type="submit">Open track</button>
      </form>
      <p role="status">{status}</p>
      {track && (
        <>
          <p>Track {track.track_id}</p>
          <p>
            {track.review_state}
            {track.provisional && ' · Provisional motion'}
          </p>
          {track.flags?.length > 0 && <p>Flags: {track.flags.join(', ')}</p>}
          {track.east_rate_arcsec_per_hour != null &&
            track.north_rate_arcsec_per_hour != null && (
              <p>
                Motion (arcsec/hour, ±1σ): east{' '}
                {rate(
                  track.east_rate_arcsec_per_hour,
                  track.rate_covariance?.[0]?.[0],
                )}
                , north{' '}
                {rate(
                  track.north_rate_arcsec_per_hour,
                  track.rate_covariance?.[1]?.[1],
                )}
              </p>
            )}
          <ol aria-label="Track epochs">
            {track.epochs.map((epoch) => (
              <li key={epoch.observation_id}>
                <time dateTime={epoch.midpoint}>{epoch.midpoint}</time> ·{' '}
                {positionLabel(epoch.position)}
                {(epoch.alternatives ?? []).length > 0 && (
                  <ul aria-label="Alternative positions">
                    {epoch.alternatives.map((position, index) => (
                      <li key={index}>{positionLabel(position)}</li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  )
}
