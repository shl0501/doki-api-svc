# Push permission reporting rollout

The API records the current OS notification setting for each app installation.
It does not infer permission from an FCM token. Reporting is scoped to the
authenticated member, including a guest member, and the app unlinks its
installation on logout or account switch.

1. Apply Alembic revision `153_notification_permission` on the live dev API DB.
   It only creates a table and two indexes.
2. Deploy the API. Existing app versions continue using their push token path.
3. Grant the dashboard reader the four permission-report columns in
   `services/dashboard-reader-grants.sql`, then deploy the dashboard image.
4. Release the iOS and Android app versions with permission reporting.

The dashboard counts installations reported in the last 30 days and distinct
members with `authorized` or `provisional` status. Older installations are
unknown until the updated app opens and reports; the number is not a historical
count of everyone who ever accepted notifications.
