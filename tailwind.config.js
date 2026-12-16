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
        "primary": "var(--color-primary, #FF4D00)",
        "secondary": "var(--color-secondary, #141517)",
        "on-primary": "#ffffff",
        "on-secondary": "#ffffff",
        "primary-fixed": "#FFE5D9",
        "primary-container": "#141517",
        "on-primary-container": "#E2E0D8",
        "background": "#F6F5F0",
        "on-background": "#141517",
        "surface": "#F6F5F0",
        "surface-bright": "#ffffff",
        "surface-container-lowest": "#ffffff",
        "surface-container-low": "#FAF9F6",
        "surface-container": "#F6F5F0",
        "surface-container-high": "#EAE8E0",
        "surface-container-highest": "#E2E0D8",
        "on-surface": "#141517",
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
