/** @type {import('tailwindcss').Config} */
export default {
    darkMode: ["class"],
    content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
  	extend: {
  		colors: {
  			background: 'var(--background)',
  			foreground: 'var(--foreground)',
  			card: 'var(--card)',
  			'card-foreground': 'var(--card-foreground)',
  			popover: 'var(--popover)',
  			'popover-foreground': 'var(--popover-foreground)',
  			primary: 'var(--primary)',
  			'primary-foreground': 'var(--primary-foreground)',
  			secondary: 'var(--secondary)',
  			'secondary-foreground': 'var(--secondary-foreground)',
  			muted: 'var(--muted)',
  			'muted-foreground': 'var(--muted-foreground)',
  			accent: 'var(--accent)',
  			'accent-foreground': 'var(--accent-foreground)',
  			destructive: 'var(--destructive)',
  			border: 'var(--border)',
  			input: 'var(--input)',
  			ring: 'var(--ring)',
  			sidebar: 'var(--sidebar)',
  			'sidebar-foreground': 'var(--sidebar-foreground)',
  			'sidebar-border': 'var(--sidebar-border)',
  			success: 'var(--success)',
  			warning: 'var(--warning)',
  			canvas: 'oklch(16% 0.018 58 / <alpha-value>)',
  			surface: 'oklch(19.5% 0.018 58 / <alpha-value>)',
  			raised: 'oklch(23% 0.021 58 / <alpha-value>)',
  			paper: 'oklch(16% 0.018 58 / <alpha-value>)',
  			paper2: 'oklch(19.5% 0.018 58 / <alpha-value>)',
  			paper3: 'oklch(23% 0.021 58 / <alpha-value>)',
  			ink: 'oklch(96% 0.008 76 / <alpha-value>)',
  			ink2: 'oklch(87% 0.014 72 / <alpha-value>)',
  			brass: 'oklch(70% 0.17 48 / <alpha-value>)',
  			brassink: 'oklch(19% 0.04 48 / <alpha-value>)',
  			coral: 'oklch(70% 0.18 28 / <alpha-value>)',
  			ok: 'oklch(76% 0.13 151 / <alpha-value>)',
  			warn: 'oklch(80% 0.14 82 / <alpha-value>)',
  			danger: 'oklch(70% 0.18 28 / <alpha-value>)'
  		},
  		fontFamily: {
  			display: 'var(--font-display)',
  			heading: 'var(--font-heading)',
  			body: 'var(--font-body)',
  			sans: 'var(--font-body)',
  			serif: 'var(--font-display)',
  			mono: 'var(--font-mono)'
  		},
  		borderColor: {
  			rule: 'var(--color-rule)',
  			rule2: 'var(--color-rule-strong)'
  		},
  		borderRadius: {
  			card: 'var(--radius-card)',
  			input: 'var(--radius-input)'
  		},
  		fontSize: {
  			micro: [
  				'10.5px',
  				{
  					letterSpacing: '0.10em'
  				}
  			]
  		},
  		transitionTimingFunction: {
  			out: 'var(--ease-out)'
  		},
  		animation: {
  			'pulse-slow': 'pulse 3s cubic-bezier(0.4, 0, 0.6, 1) infinite',
  			fade: 'fadeIn 0.4s var(--ease-out)',
  			'slide-in-left': 'slideInLeft 0.24s var(--ease-out)',
  			'sheet-up': 'sheetUp 0.26s var(--ease-out)',
  			'accordion-down': 'accordion-down 0.2s ease-out',
  			'accordion-up': 'accordion-up 0.2s ease-out'
  		},
  		keyframes: {
  			fadeIn: {
  				from: {
  					opacity: '0'
  				},
  				to: {
  					opacity: '1'
  				}
  			},
  			slideInLeft: {
  				from: {
  					transform: 'translateX(-100%)'
  				},
  				to: {
  					transform: 'translateX(0)'
  				}
  			},
  			sheetUp: {
  				from: {
  					transform: 'translateY(12px)',
  					opacity: '0'
  				},
  				to: {
  					transform: 'translateY(0)',
  					opacity: '1'
  				}
  			},
  			'accordion-down': {
  				from: {
  					height: '0'
  				},
  				to: {
  					height: 'var(--radix-accordion-content-height)'
  				}
  			},
  			'accordion-up': {
  				from: {
  					height: 'var(--radix-accordion-content-height)'
  				},
  				to: {
  					height: '0'
  				}
  			}
  		}
  	}
  },
  plugins: [],
}
