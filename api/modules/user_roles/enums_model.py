from enum import StrEnum


class UserRoleType(StrEnum):
    ADMIN = "admin"
    CUSTOM = "custom"


class RolePermission(StrEnum):

    CREATE_CONTACT = "create_contact"
    CREATE_MULTIPLE_CONTACTS = "create_multiple_contacts"

    CREATE_TEMPLATE = "create_template"

    CREATE_BROADCAST = "create_broadcast"

    MANAGE_WHATSAPP = "manage_whatsapp"
