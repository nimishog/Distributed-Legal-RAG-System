/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  // The `dark` class on <html> is set before first paint by index.html and
  // kept in sync by src/lib/theme.js. Dark is the default.
  darkMode: 'class',
  theme: {
    extend: {
      // Cool greys and one clear blue, after Google AI Studio's palette
      // (#121317 ground, #18191d cards, #b2bbc5 muted text, #2e96ff accent).
      colors: {
        ink: {
          50: '#f6f8fa',
          100: '#eceff3',
          200: '#dde2e8',
          300: '#b2bbc5',
          400: '#959dab',
          500: '#737987',
          600: '#565b66',
          700: '#3a3d44',
          800: '#2a2c31',
          850: '#1e1f23',
          900: '#18191d',
          950: '#121317',
        },
        azure: {
          50: '#eef6ff',
          100: '#d9ebff',
          200: '#b5d7ff',
          300: '#8ab8ff',
          400: '#5ea8ff',
          500: '#2e96ff',
          600: '#1a7ae6',
          700: '#145fc0',
          800: '#164e98',
          900: '#173f75',
        },
      },
      fontFamily: {
        sans: ['"Google Sans Flex"', 'system-ui', 'sans-serif'],
        mono: ['"Google Sans Code"', 'ui-monospace', 'monospace'],
      },
      animation: {
        'fade-in': 'fadeIn 0.4s ease-out both',
        'fade-in-up': 'fadeInUp 0.5s ease-out both',
        blink: 'blink 1.05s step-end infinite',
        'bounce-dot': 'bounceDot 1.2s ease-in-out infinite',
        // Status label leaving when the stage changes (entering: .status-label-in in globals.css).
        'status-out': 'statusOut 0.25s ease-in both',
        // Indeterminate sweep inside the active progress segment.
        sweep: 'sweep 1.4s cubic-bezier(0.45, 0, 0.55, 1) infinite',
        // Soft ring around the avatar while working.
        'soft-ping': 'softPing 1.8s cubic-bezier(0, 0, 0.2, 1) infinite',
        // Menus and popovers opening.
        'pop-in': 'popIn 0.16s cubic-bezier(0.22, 1, 0.36, 1) both',
      },
      keyframes: {
        fadeIn: {
          '0%': { opacity: '0' },
          '100%': { opacity: '1' },
        },
        fadeInUp: {
          '0%': { opacity: '0', transform: 'translateY(12px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
        blink: {
          '0%, 100%': { opacity: '1' },
          '50%': { opacity: '0' },
        },
        bounceDot: {
          '0%, 80%, 100%': { transform: 'translateY(0)', opacity: '0.4' },
          '40%': { transform: 'translateY(-4px)', opacity: '1' },
        },
        statusOut: {
          '0%': { opacity: '1', transform: 'translateY(0)' },
          '100%': { opacity: '0', transform: 'translateY(-6px)' },
        },
        sweep: {
          '0%': { transform: 'translateX(-100%)' },
          '100%': { transform: 'translateX(250%)' },
        },
        popIn: {
          '0%': { opacity: '0', transform: 'translateY(4px) scale(0.97)' },
          '100%': { opacity: '1', transform: 'translateY(0) scale(1)' },
        },
        softPing: {
          '0%': { transform: 'scale(1)', opacity: '0.55' },
          '80%, 100%': { transform: 'scale(1.6)', opacity: '0' },
        },
      },
    },
  },
  plugins: [],
};
