# Base image configured for Playwright
FROM mcr.microsoft.com/playwright:v1.47.0-jammy

# Set working directory
WORKDIR /app

# Copy package files
COPY package*.json ./

# Install dependencies
# Using npm ci for clean, deterministic install
RUN npm ci

# Copy the rest of the application code
COPY . .

# Build the TypeScript code
RUN npm run build

# Expose any ports if your application acts as an API server
# EXPOSE 3000

# Run the production build
CMD ["npm", "start"]
