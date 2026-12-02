const spectrumFields = [
  'archive_id',
  'observation_time',
  'status',
  'wavelength_um',
  'bandwidth_um',
  'flux_ujy',
  'flux_uncertainty_ujy',
  'wavelength_provenance',
  'response_provenance',
]

const lightCurveFields = [
  'plane_selector',
  'passband_key',
  'upper_limit_ujy',
  'limit_sigma',
  'limit_confidence',
  'flux_method',
]

function cell(value) {
  if (typeof value === 'number')
    return Number.isFinite(value) ? String(value) : ''
  if (typeof value !== 'string') return ''
  // Keep spreadsheet apps from evaluating text fields as formulas.
  const safe = /^[\t\r\n]|^\s*[=+@-]/.test(value) ? "'" + value : value
  return '"' + safe.replaceAll('"', '""') + '"'
}

export function measurementCsv(sourceId, rows, endpoint) {
  const fields =
    endpoint === 'lightcurve'
      ? [...spectrumFields, ...lightCurveFields]
      : spectrumFields
  return (
    [
      ['source_id', ...fields].join(','),
      ...rows.map((row) =>
        [cell(sourceId), ...fields.map((field) => cell(row[field]))].join(','),
      ),
    ].join('\r\n') + '\r\n'
  )
}

export function downloadMeasurements(sourceId, rows, endpoint) {
  const url = URL.createObjectURL(
    new Blob([measurementCsv(sourceId, rows, endpoint)], {
      type: 'text/csv;charset=utf-8',
    }),
  )
  const link = document.createElement('a')
  link.href = url
  link.download = `${sourceId}-${endpoint}.csv`
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
