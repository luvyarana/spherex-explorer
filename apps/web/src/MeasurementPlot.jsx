import { useEffect, useRef } from 'react'

function extent(values) {
  let low = Infinity
  let high = -Infinity
  for (const value of values) {
    low = Math.min(low, value)
    high = Math.max(high, value)
  }
  const padding = (high - low) * 0.08 || 1
  return [low - padding, high + padding]
}

function Plot({ points, label, spectrum }) {
  const canvas = useRef(null)
  useEffect(() => {
    const ctx = canvas.current.getContext('2d')
    if (!ctx) return
    const [left, right] = extent(points.map(({ x }) => x))
    const [bottom, top] = extent(
      points.flatMap(({ y, error }) => [y - error, y + error]),
    )
    const px = (x) => 80 + ((x - left) / (right - left)) * 680
    const py = (y) => 210 - ((y - bottom) / (top - bottom)) * 180
    ctx.clearRect(0, 0, 800, 260)
    ctx.font = '14px system-ui'
    ctx.fillStyle = '#b8c8dc'
    ctx.strokeStyle = '#526780'
    ctx.strokeRect(80, 30, 680, 180)
    ctx.fillText('Flux (µJy)', 80, 20)
    for (const fraction of [0, 0.5, 1]) {
      const y = bottom + fraction * (top - bottom)
      ctx.fillText(y.toPrecision(3), 4, py(y) + 5)
    }
    for (const [fraction, x] of [
      [0, left],
      [1, right],
    ]) {
      ctx.textAlign = fraction ? 'right' : 'left'
      ctx.fillText(
        spectrum
          ? x.toPrecision(4) + ' µm'
          : new Date(x).toISOString().slice(0, 16).replace('T', ' ') + ' UTC',
        px(x),
        234,
      )
    }
    ctx.textAlign = 'left'
    for (const { x, y, error, limit } of points) {
      const cx = px(x)
      const cy = py(y)
      ctx.strokeStyle = limit ? '#ffdc9b' : '#79dce9'
      ctx.fillStyle = ctx.strokeStyle
      ctx.beginPath()
      if (limit) {
        ctx.moveTo(cx - 5, cy - 4)
        ctx.lineTo(cx + 5, cy - 4)
        ctx.lineTo(cx, cy + 5)
        ctx.closePath()
      } else {
        ctx.moveTo(cx, py(y - error))
        ctx.lineTo(cx, py(y + error))
        ctx.stroke()
        ctx.beginPath()
        ctx.arc(cx, cy, 4, 0, Math.PI * 2)
      }
      ctx.fill()
    }
  }, [points, spectrum])

  return (
    <figure>
      <figcaption>
        {label}. Dots show flux with uncertainty where available. Triangles show
        upper limits.
      </figcaption>
      <canvas
        ref={canvas}
        width={800}
        height={260}
        aria-label={label + '. Exact values and gaps are listed below.'}
      />
    </figure>
  )
}

export default function MeasurementPlot({ rows, spectrum }) {
  const groups = new Map()
  for (const row of rows) {
    const limit = row.status === 'upper_limit'
    if (!limit && row.status !== 'measured') continue
    const x = spectrum ? row.wavelength_um : Date.parse(row.observation_time)
    const y = limit ? row.upper_limit_ujy : row.flux_ujy
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue
    const sigma = row.flux_uncertainty_ujy
    const error = !limit && Number.isFinite(sigma) && sigma > 0 ? sigma : 0
    const label = spectrum
      ? 'Spectrum'
      : row.passband_key
        ? `Passband ${row.passband_key}`
        : 'Unassigned passband'
    if (!groups.has(label)) groups.set(label, [])
    groups.get(label).push({ x, y, error, limit })
  }
  return [...groups].map(([label, points]) => (
    <Plot key={label} label={label} points={points} spectrum={spectrum} />
  ))
}
