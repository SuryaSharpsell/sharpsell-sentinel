/** @type {import('tailwindcss').Config} */
// Sharpsell brand: crimson-magenta primary, deep plum for dark surfaces, sun-yellow accent, warm off-white canvas.
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: { sans: ["Inter", "ui-sans-serif", "system-ui", "-apple-system", "sans-serif"] },
      colors: {
        brand: {
          50: "#fdf2f6", 100: "#fbe4ec", 200: "#f6c4d6", 300: "#ee97b6", 400: "#e0628f",
          500: "#cc2e6a", 600: "#b3124f", 700: "#960d42", 800: "#7a0e39", 900: "#4a0a24", 950: "#2a0715",
        },
        plum: { 700: "#4a0a24", 800: "#3a0a1f", 900: "#260616", 950: "#16030c" },
        sun: { 50: "#fff8e1", 100: "#ffefb3", 300: "#ffd34d", 400: "#ffc21a", 500: "#f5b400", 600: "#c99000" },
        canvas: "#faf7f5",
      },
      boxShadow: {
        brand: "0 8px 24px -8px rgba(179, 18, 79, 0.45)",
        soft: "0 1px 2px rgba(38, 6, 22, 0.04), 0 4px 16px -6px rgba(38, 6, 22, 0.08)",
      },
    },
  },
  plugins: [],
};
