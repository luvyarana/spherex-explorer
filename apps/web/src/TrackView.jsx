import { useEffect, useRef, useState } from 'react'

function positionLabel(position) {
  return position
    ? `RA ${position.ra_deg}°, Dec ${position.dec_deg}°`
    : 'No detection'
}

export default function TrackView() {
  const [track, setTrack] = useState(null)
  const [status, setStatus] = useState('')
  const pending = useRef(null)
  useEffect(() => () => pending.current?.abort(), [])

  async function lookup(event) {
    event.preventDefault()
    const id = new FormData(event.currentTarget).get('track').trim()
    if (!/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(id)) {
      setStatus('Enter a valid track UUID.')
      return
    }
    pending.current?.abort()
    const controller = new AbortController()
    pending.current = controller
    const timeout = setTimeout(() => controller.abort(), 15000)
    setTrack(null)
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
        !Array.isArray(result.epochs)
      ) {
        throw new Error('Invalid track response')
      }
      if (controller.signal.aborted) return
      setTrack(result)
      setStatus('')
    } catch {
      if (pending.current === controller)
        setStatus('Could not load the track. Try again.')
    } finally {
      clearTimeout(timeout)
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
          <p>
            {track.review_state}
            {track.provisional && ' · Provisional motion'}
          </p>
          {track.flags?.length > 0 && <p>Flags: {track.flags.join(', ')}</p>}
          {track.east_rate_arcsec_per_hour != null &&
            track.north_rate_arcsec_per_hour != null && (
              <p>
                Motion (arcsec/hour): east {track.east_rate_arcsec_per_hour},
                north {track.north_rate_arcsec_per_hour}
              </p>
            )}
          <ol aria-label="Track epochs">
            {track.epochs.map((epoch) => (
              <li key={epoch.observation_id}>
                <time dateTime={epoch.midpoint}>{epoch.midpoint}</time> ·{' '}
                {positionLabel(epoch.position)}
                {epoch.alternatives.length > 0 && (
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
