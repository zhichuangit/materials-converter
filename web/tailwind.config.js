/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        primary: { DEFAULT: '#0369A1', hover: '#075985', soft: '#E0F2FE' },
        secondary: '#0EA5E9',
        success: { DEFAULT: '#16A34A', soft: '#DCFCE7' },
        warning: { DEFAULT: '#D97706', soft: '#FEF3C7' },
        danger: { DEFAULT: '#DC2626', soft: '#FEE2E2' },
        violet: { DEFAULT: '#6D28D9', soft: '#EDE9FE' },
        bg: '#F6F8FB',
        surface: { DEFAULT: '#FFFFFF', 2: '#F1F5F9' },
        line: '#E2E8F0',
        ink: { DEFAULT: '#0F172A', muted: '#64748B', soft: '#94A3B8' },
        sidebar: { DEFAULT: '#0C4A6E', text: '#E0F2FE' },
        console: { DEFAULT: '#0B1220', text: '#CBD5E1' },
      },
      fontFamily: {
        sans: ['"Fira Sans"', '"Microsoft YaHei"', '"Noto Sans SC"', 'system-ui', 'sans-serif'],
        mono: ['"Fira Code"', '"Cascadia Mono"', 'Consolas', 'monospace'],
      },
      borderRadius: { sm: '8px', md: '12px', lg: '16px' },
      boxShadow: {
        card: '0 1px 2px rgba(15,23,42,.04), 0 1px 3px rgba(15,23,42,.05)',
        lift: '0 8px 22px rgba(15,23,42,.09), 0 2px 6px rgba(15,23,42,.05)',
        pop: '0 16px 40px rgba(15,23,42,.18)',
      },
      transitionTimingFunction: { DEFAULT: 'cubic-bezier(.2,.8,.2,1)' },
    },
  },
  plugins: [],
}