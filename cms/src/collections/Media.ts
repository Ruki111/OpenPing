import type { CollectionConfig } from 'payload'

export const Media: CollectionConfig = {
  slug: 'media',
  access: {
    read: () => true,
  },
  fields: [
    {
      name: 'alt',
      type: 'text',
      required: true,
    },
  ],
  // shortcut: files go on local disk (a Docker volume); move to S3 storage if the CMS runs on more than one server.
  upload: { staticDir: process.env.MEDIA_DIR || 'media' },
}
