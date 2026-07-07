const chartFontFamily =
  '-apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei UI", "PingFang SC", "Hiragino Sans GB", Arial, sans-serif'

// 统一图表文字，避免 Chart.js 默认字体在中文和高分屏环境下显得偏轻。
const chartLabelFont = {
  family: chartFontFamily,
  size: 13,
  weight: '600',
  lineHeight: 1.35,
}

const chartTickFont = {
  family: chartFontFamily,
  size: 12,
  weight: '600',
  lineHeight: 1.35,
}

export function makeLineChartData(labels, datasets) {
  return {
    labels,
    datasets: datasets.map((dataset) => ({
      borderWidth: 2.4,
      pointRadius: 0,
      pointHitRadius: 14,
      pointHoverRadius: 4,
      pointHoverBorderWidth: 2,
      tension: 0.36,
      cubicInterpolationMode: 'monotone',
      fill: dataset.fill ?? 'origin',
      spanGaps: true,
      ...dataset,
    })),
  }
}

function createChartOptions({ xTicks = 8, yTicks = 6 } = {}) {
  return {
    responsive: true,
    maintainAspectRatio: false,
    animation: {
      duration: 620,
      easing: 'easeOutQuart',
    },
    animations: {
      colors: {
        duration: 260,
      },
      y: {
        duration: 620,
        easing: 'easeOutQuart',
      },
    },
    interaction: {
      intersect: false,
      mode: 'index',
    },
    elements: {
      line: {
        borderCapStyle: 'round',
        borderJoinStyle: 'round',
      },
      point: {
        backgroundColor: '#ffffff',
        borderWidth: 2,
        hoverBackgroundColor: '#ffffff',
      },
    },
    layout: {
      padding: {
        top: 8,
        right: 12,
        bottom: 2,
        left: 2,
      },
    },
    plugins: {
      legend: {
        position: 'bottom',
        labels: {
          boxWidth: 8,
          boxHeight: 8,
          color: '#1d1d1f',
          font: chartLabelFont,
          padding: 16,
          pointStyle: 'circle',
          usePointStyle: true,
        },
      },
      tooltip: {
        titleFont: chartLabelFont,
        bodyFont: chartTickFont,
        titleColor: '#ffffff',
        bodyColor: '#ffffff',
        backgroundColor: 'rgba(29, 29, 31, 0.92)',
        borderColor: 'rgba(255, 255, 255, 0.12)',
        borderWidth: 1,
        boxPadding: 4,
        cornerRadius: 10,
        displayColors: true,
        padding: 12,
        usePointStyle: true,
      },
    },
    scales: {
      x: {
        border: {
          color: 'rgba(60, 60, 67, 0.18)',
        },
        grid: {
          color: 'rgba(60, 60, 67, 0.08)',
          drawTicks: false,
        },
        ticks: {
          color: '#424245',
          font: chartTickFont,
          maxTicksLimit: xTicks,
          padding: 10,
        },
      },
      y: {
        border: {
          color: 'rgba(60, 60, 67, 0.18)',
        },
        grid: {
          color: 'rgba(60, 60, 67, 0.10)',
          drawTicks: false,
        },
        ticks: {
          color: '#424245',
          font: chartTickFont,
          maxTicksLimit: yTicks,
          padding: 10,
        },
      },
    },
  }
}

export const chartOptions = createChartOptions()

export const compactChartOptions = createChartOptions({
  xTicks: 6,
  yTicks: 5,
})
