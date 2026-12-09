tailwind.config = {
  theme: {
    extend: {
      colors: {
        'light-primary': '#005524',
        'light-on-primary': '#FFFFFF',
        'light-primary-container': '#007032',
        'light-secondary': '#875300',
        'light-error': '#BA1A1A',
        'light-surface': '#F6FBF2',
        'light-surface-container-lowest': '#FFFFFF',
        'light-surface-container-low': '#F0F5EC',
        'light-surface-container': '#EAEFE6',
        'light-on-surface': '#181D18',
        'light-on-surface-variant': '#3F493F',
        'light-outline': '#6F7A6E',
        'light-outline-variant': '#BECABC',
      },
      borderRadius: { sm: '4px', DEFAULT: '8px', md: '12px', lg: '16px', xl: '24px' },
      spacing: { 'gutter-xs': '4px', 'gutter-sm': '8px', 'gutter-md': '16px', 'gutter-lg': '24px', 'gutter-xl': '32px' },
      fontFamily: { headline: ['"Crimson Pro"', 'serif'], body: ['"Recursive"', 'sans-serif'], label: ['"Recursive"', 'sans-serif'] },
      fontSize: {
        'headline-lg': ['32px', { lineHeight: '38px', letterSpacing: '-0.25px', fontWeight: '700' }],
        'title-lg': ['20px', { lineHeight: '26px', fontWeight: '600' }],
        'body-lg': ['16px', { lineHeight: '24px' }],
        'body-md': ['15px', { lineHeight: '22.5px' }],
        'label-lg': ['14px', { lineHeight: '20px', fontWeight: '500' }],
        'label-sm': ['12px', { lineHeight: '16px', fontWeight: '500' }],
      },
      transitionDuration: { 'state-change': '120ms' },
      transitionTimingFunction: { 'state-change': 'ease-out' },
    },
  },
};
