import { createElement, useCallback, useState } from 'react'

function ShinyText({
  text,
  as = 'span',
  disabled = false,
  speed = 3,
  className = '',
  color = '#b5b5b5',
  shineColor = '#ffffff',
  spread = 120,
  yoyo = false,
  pauseOnHover = false,
  direction = 'left',
  delay = 0,
}) {
  const [isPaused, setIsPaused] = useState(false)

  const handleMouseEnter = useCallback(() => {
    if (pauseOnHover) setIsPaused(true)
  }, [pauseOnHover])

  const handleMouseLeave = useCallback(() => {
    if (pauseOnHover) setIsPaused(false)
  }, [pauseOnHover])

  const animationDirection = yoyo
    ? direction === 'left' ? 'alternate' : 'alternate-reverse'
    : direction === 'left' ? 'normal' : 'reverse'

  return createElement(
    as,
    {
      className: `shiny-text ${disabled ? 'shiny-text-disabled' : ''} ${className}`.trim(),
      style: {
        '--shiny-base': color,
        '--shiny-color': shineColor,
        '--shiny-spread': `${spread}deg`,
        '--shiny-duration': `${speed}s`,
        '--shiny-delay': `${delay}s`,
        '--shiny-direction': animationDirection,
        animationPlayState: disabled || isPaused ? 'paused' : 'running',
      },
      onMouseEnter: handleMouseEnter,
      onMouseLeave: handleMouseLeave,
    },
    text,
  )
}

export default ShinyText
