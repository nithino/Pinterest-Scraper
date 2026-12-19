const fs = require('fs');
fs.mkdirSync('dist/nodes/PinterestScraper', { recursive: true });
fs.copyFileSync('nodes/PinterestScraper/pinterest.svg', 'dist/nodes/PinterestScraper/pinterest.svg');
