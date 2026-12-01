/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: "class",
  content: [
    "./logistics/templates/**/*.html",
    "./logistics/static/**/*.js",
    "./urban_saas/templates/**/*.html"
  ],
  theme: {
    extend: {
      colors: {
        "primary": "var(--color-primary, #0f3d91)",
        "secondary": "var(--color-secondary, #0ea5e9)",
        "on-primary": "#ffffff",
        "on-secondary": "#ffffff",
        "primary-fixed": "#dce1ff",
        "primary-container": "#1e3a8a",
        "on-primary-container": "#90a8ff",
        "background": "#f8f9fb",
        "on-background": "#191c1e",
        "surface": "#f8f9fb",
        "surface-bright": "#ffffff",
        "surface-container-lowest": "#ffffff",
        "surface-container-low": "#f3f4f6",
        "surface-container": "#edeef0",
        "surface-container-high": "#e7e8ea",
        "surface-container-highest": "#e1e2e4",
        "on-surface": "#191c1e",
        "on-surface-variant": "#444651",
        "outline": "#757682",
        "outline-variant": "#c5c5d3",
        "error": "#ba1a1a",
        "error-container": "#ffdad6",
        "on-error": "#ffffff",
        "on-error-container": "#93000a"
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'sans-serif'],
      },
      boxShadow: {
        'elevation-1': '0 1px 3px rgba(0,0,0,0.08), 0 1px 2px rgba(0,0,0,0.06)',
        'elevation-2': '0 4px 12px rgba(15,23,42,0.08), 0 2px 4px rgba(15,23,42,0.04)',
        'elevation-3': '0 12px 28px rgba(15,23,42,0.12), 0 4px 10px rgba(15,23,42,0.06)',
      }
    }
  },
  plugins: [
    require('@tailwindcss/forms'),
    require('@tailwindcss/container-queries')
  ]
}
