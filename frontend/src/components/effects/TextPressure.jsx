import { useMemo, useState } from 'react'

function TextPressure({ text, className = '' }) {
  const characters = useMemo(() => Array.from(text), [text])
  const [focusIndex, setFocusIndex] = useState(-1)

  return (
    <span
      className={`text-pressure ${className}`}
      onMouseLeave={() => setFocusIndex(-1)}
      aria-label={text}
    >
      {characters.map((character, index) => {
        const distance = focusIndex < 0 ? 4 : Math.abs(index - focusIndex)
        const pressure = Math.max(0, 1 - distance / 5)
        return (
          <span
            key={`${character}-${index}`}
            aria-hidden="true"
            style={{
              '--pressure': pressure,
              fontWeight: Math.round(560 + pressure * 260),
            }}
            onMouseEnter={() => setFocusIndex(index)}
          >
            {character === ' ' ? '\u00a0' : character}
          </span>
        )
      })}
    </span>
  )
}

export default TextPressure
