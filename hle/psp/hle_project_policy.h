/* The build audience, chosen by the pack or the converter (ps2rc/convert/audience.py). */
#ifndef HLE_PROJECT_POLICY_H
#define HLE_PROJECT_POLICY_H
#if (defined(HLE_AUDIENCE_PRIVATE_QA) + defined(HLE_AUDIENCE_PHYSICAL_PSP) + defined(HLE_AUDIENCE_GENERAL_PSP)) > 1
#error Select exactly one build audience
#endif
#if defined(HLE_AUDIENCE_PHYSICAL_PSP)
#define HLE_BUILD_AUDIENCE_NAME "physical-psp"
#elif defined(HLE_AUDIENCE_PRIVATE_QA)
#define HLE_BUILD_AUDIENCE_NAME "private-qa"
#else
#define HLE_BUILD_AUDIENCE_NAME "general-psp"
#endif
#endif
