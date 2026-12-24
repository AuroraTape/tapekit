// Copyright 2026, Aurora Tape Project contributors. All rights reserved.
// SPDX-License-Identifier: BSD-3-Clause
/*
 * SCSI pass-through for tapekit on macOS.
 *
 * tapekit.macos loads this library with ctypes. Every argument is an integer
 * or a byte buffer, so no structure has to be described in Python. The library
 * builds no CDB and reads no response: it lists devices, opens one, sends the
 * CDB it is given, and returns the status, the data, and the sense data.
 */

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOCFPlugIn.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/scsi/SCSITaskLib.h>

/* Return values. tapekit.macos has the same numbers. */
#define TK_OK          0
#define TK_NO_DEVICE  -1  /* no device with this type and index */
#define TK_BUSY       -2  /* another process holds the device */
#define TK_IOKIT      -3  /* an IOKit call failed; *detail is its IOReturn */
#define TK_NO_MEMORY  -4
#define TK_ARGUMENT   -5
#define TK_DELIVERY   -6  /* the task did not complete; *detail is its task status */

#define TK_DIRECTION_NONE 0
#define TK_DIRECTION_IN   1  /* device to host */
#define TK_DIRECTION_OUT  2  /* host to device */

#define TK_SENSE_LEN kSenseDefaultSize

struct tk_device {
	io_service_t            service;
	IOCFPlugInInterface     **plugin;
	SCSITaskDeviceInterface **interface;
	SCSITaskInterface       **task;
	int                     exclusive;
};

static void set_detail(uint32_t *detail, uint32_t value)
{
	if (detail)
		*detail = value;
}

/*
 * Iterate over the devices of one peripheral device type that accept SCSI
 * tasks from user space. The order of the iterator is the device index.
 */
static IOReturn matching_services(int device_type, io_iterator_t *iterator)
{
	CFMutableDictionaryRef matching, properties;
	CFNumberRef type;
	SInt32 type_value = device_type;

	matching = CFDictionaryCreateMutable(kCFAllocatorDefault, 0,
		&kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
	properties = CFDictionaryCreateMutable(kCFAllocatorDefault, 0,
		&kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
	type = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &type_value);
	if (!matching || !properties || !type) {
		if (matching) CFRelease(matching);
		if (properties) CFRelease(properties);
		if (type) CFRelease(type);
		return kIOReturnNoMemory;
	}

	CFDictionarySetValue(properties, CFSTR(kIOPropertySCSITaskDeviceCategory),
		CFSTR(kIOPropertySCSITaskUserClientDevice));
	CFDictionarySetValue(properties, CFSTR(kIOPropertySCSIPeripheralDeviceType), type);
	CFDictionarySetValue(matching, CFSTR(kIOPropertyMatchKey), properties);
	CFRelease(properties);
	CFRelease(type);

	/* IOServiceGetMatchingServices releases the matching dictionary. */
	return IOServiceGetMatchingServices(MACH_PORT_NULL, matching, iterator);
}

/* Copy a string property of the service into buf, or leave buf empty. */
static void string_property(io_service_t service, CFStringRef key, char *buf, size_t size)
{
	CFTypeRef value;

	buf[0] = '\0';
	value = IORegistryEntrySearchCFProperty(service, kIOServicePlane, key, kCFAllocatorDefault,
		kIORegistryIterateRecursively | kIORegistryIterateParents);
	if (!value)
		return;
	if (CFGetTypeID(value) != CFStringGetTypeID() ||
	    !CFStringGetCString(value, buf, size, kCFStringEncodingUTF8))
		buf[0] = '\0';
	CFRelease(value);
}

/*
 * Describe the devices of one peripheral device type.
 *
 * Writes one line per device into buf, in index order: vendor, product, and
 * revision, separated by tabs and ended by a newline. Lines that do not fit
 * are left out. Returns the number of devices, or a negative TK_ value.
 */
int tk_list(int device_type, char *buf, size_t size, uint32_t *detail)
{
	io_iterator_t iterator = IO_OBJECT_NULL;
	io_service_t service;
	IOReturn kr;
	size_t used = 0;
	int count = 0;

	if (!buf || size == 0)
		return TK_ARGUMENT;
	buf[0] = '\0';

	kr = matching_services(device_type, &iterator);
	if (kr != kIOReturnSuccess) {
		set_detail(detail, kr);
		return kr == kIOReturnNoMemory ? TK_NO_MEMORY : TK_IOKIT;
	}

	while ((service = IOIteratorNext(iterator))) {
		char vendor[64], product[64], revision[64], line[200];
		int len;

		string_property(service, CFSTR("Vendor Identification"), vendor, sizeof(vendor));
		string_property(service, CFSTR("Product Identification"), product, sizeof(product));
		string_property(service, CFSTR("Product Revision Level"), revision, sizeof(revision));
		IOObjectRelease(service);

		len = snprintf(line, sizeof(line), "%s\t%s\t%s\n", vendor, product, revision);
		if (used + (size_t)len < size) {
			memcpy(buf + used, line, (size_t)len + 1);
			used += (size_t)len;
		}
		count++;
	}
	IOObjectRelease(iterator);

	return count;
}

/*
 * Close a device opened by tk_open. NULL is accepted.
 */
void tk_close(void *handle)
{
	struct tk_device *dev = handle;

	if (!dev)
		return;
	if (dev->task)
		(*dev->task)->Release(dev->task);
	if (dev->interface) {
		if (dev->exclusive)
			(*dev->interface)->ReleaseExclusiveAccess(dev->interface);
		(*dev->interface)->Release(dev->interface);
	}
	/* The kernel keeps the device's user client until the plug-in is destroyed. */
	if (dev->plugin)
		IODestroyPlugInInterface(dev->plugin);
	if (dev->service != IO_OBJECT_NULL)
		IOObjectRelease(dev->service);
	free(dev);
}

/*
 * Open the device with this peripheral device type and index.
 *
 * IOKit sends tasks only for a client that has exclusive access, so this
 * takes it. That is exclusive access to the user client on this host. No
 * SCSI reservation is made and no command is sent to the device.
 */
int tk_open(int device_type, int index, void **handle, uint32_t *detail)
{
	struct tk_device *dev;
	io_iterator_t iterator = IO_OBJECT_NULL;
	io_service_t service;
	IOReturn kr;
	HRESULT hr;
	SInt32 score = 0;
	int i = 0;

	if (!handle || index < 0)
		return TK_ARGUMENT;
	*handle = NULL;

	dev = calloc(1, sizeof(*dev));
	if (!dev)
		return TK_NO_MEMORY;

	kr = matching_services(device_type, &iterator);
	if (kr != kIOReturnSuccess) {
		set_detail(detail, kr);
		free(dev);
		return kr == kIOReturnNoMemory ? TK_NO_MEMORY : TK_IOKIT;
	}
	while ((service = IOIteratorNext(iterator))) {
		if (i++ == index) {
			dev->service = service;
			break;
		}
		IOObjectRelease(service);
	}
	IOObjectRelease(iterator);
	if (dev->service == IO_OBJECT_NULL) {
		free(dev);
		return TK_NO_DEVICE;
	}

	kr = IOCreatePlugInInterfaceForService(dev->service, kIOSCSITaskDeviceUserClientTypeID,
		kIOCFPlugInInterfaceID, &dev->plugin, &score);
	if (kr != kIOReturnSuccess) {
		/* A device has one user client. kIOReturnNoResources means it is taken. */
		set_detail(detail, kr);
		dev->plugin = NULL;
		tk_close(dev);
		return kr == kIOReturnNoResources ? TK_BUSY : TK_IOKIT;
	}

	hr = (*dev->plugin)->QueryInterface(dev->plugin,
		CFUUIDGetUUIDBytes(kIOSCSITaskDeviceInterfaceID), (LPVOID *)&dev->interface);
	if (hr != S_OK || !dev->interface) {
		set_detail(detail, (uint32_t)hr);
		dev->interface = NULL;
		tk_close(dev);
		return TK_IOKIT;
	}

	kr = (*dev->interface)->ObtainExclusiveAccess(dev->interface);
	if (kr != kIOReturnSuccess) {
		set_detail(detail, kr);
		tk_close(dev);
		return (kr == kIOReturnBusy || kr == kIOReturnExclusiveAccess) ? TK_BUSY : TK_IOKIT;
	}
	dev->exclusive = 1;

	dev->task = (*dev->interface)->CreateSCSITask(dev->interface);
	if (!dev->task) {
		tk_close(dev);
		return TK_NO_MEMORY;
	}

	*handle = dev;
	return TK_OK;
}

/*
 * Send one CDB.
 *
 * data is the buffer of the data phase and data_len its size; both are
 * ignored when direction is TK_DIRECTION_NONE. sense must have room for
 * TK_SENSE_LEN bytes and is filled with zeros when the device sent no sense
 * data. *transferred receives the number of data bytes actually moved.
 *
 * Returns TK_OK when the device completed the task, whatever *status is.
 * Returns TK_DELIVERY when it did not, for example on a timeout.
 */
int tk_execute(void *handle, const uint8_t *cdb, uint8_t cdb_len, int direction,
	void *data, uint64_t data_len, uint32_t timeout_ms,
	uint8_t *status, uint8_t *sense, uint64_t *transferred, uint32_t *detail)
{
	struct tk_device *dev = handle;
	SCSITaskInterface **task;
	SCSITaskSGElement range;
	SCSI_Sense_Data sense_data;
	SCSITaskStatus task_status = kSCSITaskStatus_No_Status;
	SCSIServiceResponse response = kSCSIServiceResponse_SERVICE_DELIVERY_OR_TARGET_FAILURE;
	UInt64 count = 0;
	UInt8 sg_direction;
	IOReturn kr;
	int ret = TK_OK;

	if (!dev || !dev->task || !cdb || !status || !sense || !transferred)
		return TK_ARGUMENT;
	task = dev->task;

	switch (direction) {
	case TK_DIRECTION_NONE: sg_direction = kSCSIDataTransfer_NoDataTransfer; break;
	case TK_DIRECTION_IN:   sg_direction = kSCSIDataTransfer_FromTargetToInitiator; break;
	case TK_DIRECTION_OUT:  sg_direction = kSCSIDataTransfer_FromInitiatorToTarget; break;
	default: return TK_ARGUMENT;
	}
	if (direction != TK_DIRECTION_NONE && (!data || data_len == 0))
		return TK_ARGUMENT;

	memset(&sense_data, 0, sizeof(sense_data));

	if (direction == TK_DIRECTION_NONE) {
		kr = (*task)->SetScatterGatherEntries(task, NULL, 0, 0, sg_direction);
	} else {
		range.address = (uintptr_t)data;
		range.length = data_len;
		kr = (*task)->SetScatterGatherEntries(task, &range, 1, data_len, sg_direction);
	}
	if (kr == kIOReturnSuccess)
		kr = (*task)->SetCommandDescriptorBlock(task, (UInt8 *)cdb, cdb_len);
	if (kr == kIOReturnSuccess)
		kr = (*task)->SetTimeoutDuration(task, timeout_ms);
	if (kr == kIOReturnSuccess)
		kr = (*task)->ExecuteTaskSync(task, &sense_data, &task_status, &count);
	if (kr == kIOReturnSuccess)
		kr = (*task)->GetSCSIServiceResponse(task, &response);

	if (kr != kIOReturnSuccess) {
		set_detail(detail, kr);
		ret = TK_IOKIT;
	} else if (response != kSCSIServiceResponse_TASK_COMPLETE) {
		/*
		 * The task status is a SCSI status only for a completed task. Here it
		 * tells why the task failed, and those values overlap the SCSI ones:
		 * a protocol timeout is 0x02, the same number as CHECK CONDITION.
		 */
		set_detail(detail, task_status);
		ret = TK_DELIVERY;
	} else {
		*status = (uint8_t)task_status;
		*transferred = count;
		memcpy(sense, &sense_data, TK_SENSE_LEN);
	}

	/* Leave nothing in the task that points to the caller's buffers. */
	(*task)->SetCommandDescriptorBlock(task, NULL, 0);
	(*task)->SetScatterGatherEntries(task, NULL, 0, 0, kSCSIDataTransfer_NoDataTransfer);

	return ret;
}
