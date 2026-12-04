# Marvel Watch accounts

1. Create a Supabase project and run `supabase_schema.sql` in its SQL editor.
2. Set `SUPABASE_URL` and `SUPABASE_KEY` (the publishable key, not the service-role or secret key) in your environment. For local development, copy `.env.example` to `.env` and enter the values. The `.env` file is ignored by Git.
3. In Authentication > URL Configuration, set the site URL to the site's login page, for example `https://marvel-watch.onrender.com/login`.
4. Configure a custom SMTP provider for email verification if opening signup to the public. The default Supabase email service is intended only for testing with team members.

The profiles and library tables use Row Level Security to isolate each user's records. The library stores catalog row IDs, which distinguish different seasons with the same IMDb ID. Each row records watched status, watchlist membership, and the latest episode and playback position.
