import './GlassIcons.css'

const gradientMapping = {
  blue: 'linear-gradient(hsl(223, 90%, 50%), hsl(208, 90%, 50%))',
  purple: 'linear-gradient(hsl(283, 90%, 50%), hsl(268, 90%, 50%))',
  red: 'linear-gradient(hsl(3, 90%, 50%), hsl(348, 90%, 50%))',
  indigo: 'linear-gradient(hsl(253, 90%, 50%), hsl(238, 90%, 50%))',
  orange: 'linear-gradient(hsl(43, 90%, 50%), hsl(28, 90%, 50%))',
  green: 'linear-gradient(hsl(123, 90%, 40%), hsl(108, 90%, 40%))',
  slate: 'linear-gradient(hsl(215, 22%, 42%), hsl(215, 18%, 28%))',
}

function backgroundStyle(color, colorful) {
  if (!colorful) return { background: 'linear-gradient(hsl(215, 18%, 40%), hsl(215, 16%, 28%))' }
  return { background: gradientMapping[color] || color }
}

function GlassIcons({ items, className = '', colorful = true, compact = false }) {
  return (
    <div className={`glass-icon-btns ${compact ? 'glass-icon-btns--compact' : ''} ${className}`}>
      {items.map((item, index) => (
        <button
          key={item.id || index}
          className={`glass-icon-btn ${item.active ? 'glass-icon-btn--active' : ''} ${item.customClass || ''}`}
          aria-label={item.label}
          title={item.label}
          type="button"
          onClick={item.onClick}
          disabled={item.disabled}
        >
          <span className="glass-icon-btn__back" style={backgroundStyle(item.color, colorful)} />
          <span className="glass-icon-btn__front">
            <span className="glass-icon-btn__icon" aria-hidden="true">
              {item.icon}
            </span>
          </span>
          <span className="glass-icon-btn__label">{item.label}</span>
        </button>
      ))}
    </div>
  )
}

export default GlassIcons
