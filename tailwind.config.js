// Build with the standalone Tailwind CLI (no Node needed):
//   tailwindcss -c tailwind.config.js -i static/css/tailwind.src.css -o static/css/tailwind.css --minify
module.exports = {
  content: ['./templates/**/*.html'],
  darkMode: 'class',
};
