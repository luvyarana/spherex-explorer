import { downloadMeasurements } from './measurementCsv.js'
import { useEffect, useRef, useState } from 'react'
import MeasurementPlot from './MeasurementPlot.jsx'

const products = [
  { endpoint: 'spectrum', label: 'Spectrum', field: 'samples' },
  { endpoint: 'lightcurve', label: 'Light curve', field: 'points' },
]

function MeasurementTable({ rows }) {
  if (!rows.length) return <p>No measurements available.</p>
  return (
    <table>
      <thead>
        <tr>
          {[
            'Archive ID',
            'Exposure midpoint',
            'Passband',
            'Wavelength (µm)',
            'Flux (µJy)',
            'Uncertainty (µJy)',
            'Upper limit (µJy)',
            'Status',
          ].map((label) => (
            <th key={label} scope="col">
              {label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, index) => (
          <tr key={index}>
            <td>{row.archive_id}</td>
            <td>
              <time dateTime={row.observation_time}>
                {row.observation_time}
              </time>
            </td>
            <td>{row.passband_key ?? '—'}</td>
            <td>{row.wavelength_um ?? '—'}</td>
            <td>{row.flux_ujy ?? '—'}</td>
            <td>{row.flux_uncertainty_ujy ?? '—'}</td>
            <td>{row.upper_limit_ujy ?? '—'}</td>
            <td>{row.status.replaceAll('_', ' ')}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

export default function SourceExplorer() {
  const [result, setResult] = useState(null)
  const [status, setStatus] = useState('')
  const pending = useRef(null)
  useEffect(
    () => () => {
      pending.current?.abort()
      pending.current = null
    },
    [],
  )

  async function openSource(event) {
    event.preventDefault()
    pending.current?.abort()
    pending.current = null
    const id = new FormData(event.currentTarget)
      .get('source')
      .trim()
      .toLowerCase()
    if (!/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/.test(id)) {
      setStatus('Enter a valid source UUID.')
      return
    }
    const controller = new AbortController()
    pending.current = controller
    const timeout = setTimeout(() => controller.abort(), 15000)
    setStatus('Loading source measurements…')
    try {
      const pages = await Promise.all(
        products.map(async ({ endpoint, field }) => {
          const response = await fetch(`/v1/sources/${id}/${endpoint}`, {
            signal: controller.signal,
          })
          if (!response.ok) throw new Error('Source lookup failed')
          const page = await response.json()
          if (
            page?.source_id !== id ||
            !Array.isArray(page[field]) ||
            !page[field].every(
              (row) =>
                row &&
                typeof row.archive_id === 'string' &&
                typeof row.observation_time === 'string' &&
                typeof row.status === 'string',
            )
          ) {
            throw new Error('Invalid source response')
          }
          return page[field]
        }),
      )
      if (pending.current !== controller || controller.signal.aborted) return
      setResult({ id, pages })
      setStatus('')
    } catch {
      controller.abort()
      if (pending.current === controller)
        setStatus('Could not load source measurements. Try again.')
    } finally {
      clearTimeout(timeout)
      if (pending.current === controller) pending.current = null
    }
  }

  return (
    <section aria-labelledby="source-explorer">
      <h2 id="source-explorer">Source measurements</h2>
      <form onSubmit={openSource}>
        <label>
          Source UUID
          <input name="source" maxLength={36} required />
        </label>
        <button type="submit">Open source</button>
      </form>
      <p role="status">{status}</p>
      {result && (
        <>
          <p>Source {result.id}</p>
          {products.map(({ endpoint, label }, index) => (
            <section
              key={endpoint}
              aria-labelledby={endpoint}
              style={{ overflowX: 'auto' }}
            >
              <h3 id={endpoint}>{label}</h3>
              <MeasurementPlot
                rows={result.pages[index]}
                spectrum={endpoint === 'spectrum'}
              />

              <MeasurementTable rows={result.pages[index]} />
              {result.pages[index].length > 0 && (
                <button
                  type="button"
                  onClick={() =>
                    downloadMeasurements(
                      result.id,
                      result.pages[index],
                      endpoint,
                    )
                  }
                >
                  Download {label.toLowerCase()} CSV
                </button>
              )}
            </section>
          ))}
        </>
      )}
    </section>
  )
}
