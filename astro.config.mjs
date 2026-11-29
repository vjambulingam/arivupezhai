import { defineConfig } from 'astro/config';
import tailwindcss from '@tailwindcss/vite';

// https://astro.build/config
export default defineConfig({
  site: 'https://arivupezhai.com',
  redirects: {
    '/palettes': '/reading-tools/'
  },
  vite: {
    plugins: [tailwindcss()]
  }
});
