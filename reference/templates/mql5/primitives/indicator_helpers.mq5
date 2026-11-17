double ReadIndicatorValue(int handle, int bufferIndex, int shift)
  {
   double values[1];
   CopyBuffer(handle, bufferIndex, shift, 1, values);
   return values[0];
  }
