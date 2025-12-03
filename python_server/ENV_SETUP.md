# Environment Configuration

Create a `.env` file in the `python_server` directory with the following configuration:

```env
# Flask Configuration
FLASK_SECRET_KEY=your-secret-key-change-in-production-use-random-string-here

# PostgreSQL Database Configuration
POSTGRES_HOST=localhost
POSTGRES_DATABASE=smart_home_db
POSTGRES_USER=iotuser
POSTGRES_PASSWORD=iotpassword
POSTGRES_PORT=5432

# Email Notification Configuration
# Set EMAIL_ENABLED=true to enable email notifications
EMAIL_ENABLED=false
EMAIL_SMTP_SERVER=smtp.gmail.com
EMAIL_SMTP_PORT=587
# Your email address (sender)
EMAIL_SENDER=your-email@gmail.com
# Your email password or app-specific password (for Gmail, use App Password)
EMAIL_SENDER_PASSWORD=your-app-password
# Comma-separated list of recipient email addresses
EMAIL_RECIPIENTS=recipient1@example.com,recipient2@example.com

# AES Encryption Key (must match ESP32)
# This is a 16-byte key for AES-128 encryption
# Change this to a secure random key in production
ENCRYPTION_KEY=MySecretKey12345
```

## Setup Instructions

1. Copy this template to create your `.env` file:
   ```bash
   cd python_server
   cp ENV_SETUP.md .env
   # Then edit .env with your actual values
   ```

2. **Flask Secret Key**: Generate a secure random string:
   ```python
   import secrets
   print(secrets.token_hex(32))
   ```

3. **Email Configuration**:
   - For Gmail, you need to use an "App Password" instead of your regular password
   - Go to Google Account → Security → 2-Step Verification → App Passwords
   - Generate an app password and use it in `EMAIL_SENDER_PASSWORD`

4. **Database Configuration**: Update with your PostgreSQL credentials

5. **Encryption Key**: Must match the key in your ESP32 code (16 bytes for AES-128)

## Notes

- The `.env` file is gitignored and should not be committed to version control
- All configuration values are optional and have defaults
- Email notifications are disabled by default (`EMAIL_ENABLED=false`)

